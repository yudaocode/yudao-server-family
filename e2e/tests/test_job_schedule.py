"""调度的启动、暂停、恢复与实际执行。"""

import datetime
import time
import unittest

from e2e_support import is_postgres, run_sql, sql_string
from test_job_binding import call, freed_handlers, job_body
from test_system_admin import ok, tag

# 写库后到调度进程按库停止调度、且已开始的执行写出日志行的余量：run.sh 的对账间隔 250ms 加执行进程启动
SETTLE_SECONDS = 1.0
# app/framework/job/JobControlClient 的 TRIGGER_UNKNOWN_MESSAGE、SYNC_UNKNOWN_MESSAGE
def job_logs(job_id):
    epoch = "EXTRACT(EPOCH FROM begin_time)" if is_postgres() else "UNIX_TIMESTAMP(begin_time)"
    rows = run_sql("SELECT id, execute_index, status, IFNULL(HEX(result), 'NULL'), IFNULL(handler_param, 'NULL'), "
                   f"end_time IS NOT NULL, {epoch} FROM infra_job_log "
                   f"WHERE job_id = {job_id} ORDER BY id;")
    return [{"id": int(r[0]), "executeIndex": int(r[1]), "status": int(r[2]),
             "result": None if r[3] == "NULL" else bytes.fromhex(r[3]).decode("utf-8"),
             "handlerParam": None if r[4] == "NULL" else r[4], "ended": r[5] == "1", "begin": float(r[6])}
            for r in rows]


def wait_logs(job_id, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while True:
        logs = job_logs(job_id)
        if predicate(logs) or time.monotonic() > deadline:
            return logs
        time.sleep(0.1)


def assert_quiet(test, job_id, seconds=3.0):
    """等调度和执行安静下来（最后一条日志已结束），再确认之后不再产生日志。

    库里的暂停、删除要等一个对账间隔才生效（php/AGENTS.md 第 13 节），这段时间里到点的触发照常开始，执行进程起来后才写
    日志行；所以先等 SETTLE_SECONDS（对账间隔加执行进程启动）再看「都已结束」，否则会把写库前一刻开始、日志行还没写出的
    那次执行算成之后的新触发（实测 PostgreSQL 一轮：恢复与删除在同一秒，下一秒整点有一次到点执行，57 毫秒后对账才发现任务
    已不在库中、停止调度）。
    """
    time.sleep(SETTLE_SECONDS)
    wait_logs(job_id, lambda rows: all(r["ended"] for r in rows), timeout=10)
    count = len(job_logs(job_id))
    time.sleep(seconds)
    test.assertEqual(len(job_logs(job_id)), count, "不应再产生执行日志")


def create_job(**overrides):
    response = call("POST", "/infra/job/create", job_body(**overrides))
    if response.get("code") != 0:
        raise AssertionError(f"创建任务失败：{response}")
    return int(response["data"])


def soft_delete(job_id):
    run_sql(f"UPDATE infra_job SET deleted = 1 WHERE id = {job_id};")


def one_shot_cron(seconds_ahead):
    """只在 seconds_ahead 秒后的那一秒触发一次的表达式（服务按默认时区 Asia/Shanghai 换算 Cron）。"""
    zone = datetime.timezone(datetime.timedelta(hours=8))
    at = datetime.datetime.now(zone).replace(microsecond=0) + datetime.timedelta(seconds=seconds_ahead)
    return f"{at.second} {at.minute} {at.hour} {at.day} {at.month} ? {at.year}"



class JobScheduleTest(unittest.TestCase):
    maxDiff = None

    def test_cron_pause_resume_delete(self):
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 调度 " + tag(), cronExpression="* * * * * ?", handlerParam="schedule-param")
            try:
                logs = wait_logs(job_id, lambda rows: len(rows) >= 2 and rows[1]["ended"])
                self.assertGreaterEqual(len(logs), 2, "开启后应自动按 Cron 触发")
                for log in logs[:2]:
                    self.assertEqual((log["executeIndex"], log["status"], log["handlerParam"]), (1, 1, "schedule-param"))
                    self.assertRegex(log["result"], r"^定时执行清理访问日志数量 \d+ 个$")

                self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
                assert_quiet(self, job_id)
                paused = len(job_logs(job_id))

                self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), ok(True))
                logs = wait_logs(job_id, lambda rows: len(rows) >= paused + 1)
                self.assertGreater(len(logs), paused, "恢复后应继续触发")

                self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), ok(True))
                assert_quiet(self, job_id)
            finally:
                soft_delete(job_id)

    def test_cron_cadence(self):
        with freed_handlers("jobLogCleanJob"):
            job_id = create_job(name="e2e 节拍 " + tag(), handlerName="jobLogCleanJob", cronExpression="0/3 * * * * ?")
            try:
                logs = wait_logs(job_id, lambda rows: len(rows) >= 3, timeout=30)
                self.assertGreaterEqual(len(logs), 3)
                gaps = [b["begin"] - a["begin"] for a, b in zip(logs, logs[1:])]
                for gap in gaps:
                    self.assertTrue(2.0 <= gap <= 4.5, f"每 3 秒一次，实际间隔 {gaps}")
            finally:
                soft_delete(job_id)

    def test_one_shot_fires_once(self):
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 一次 " + tag(), cronExpression=one_shot_cron(3))
            try:
                logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"], timeout=20)
                self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1)])
                assert_quiet(self, job_id, seconds=2.5)
            finally:
                soft_delete(job_id)

    def test_trigger_returns_true_after_ack_without_retry(self):
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 手动 " + tag(), handlerParam="manual-param", retryCount=3, retryInterval=100)
            try:
                self.assertEqual(job_logs(job_id), [])
                self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
                logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"])
                self.assertEqual([(log["executeIndex"], log["status"], log["handlerParam"]) for log in logs],
                                 [(1, 1, "manual-param")])
                # 暂停的任务也能手动触发；手动触发不重试、不改变 Cron 调度
                self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
                self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
                logs = wait_logs(job_id, lambda rows: len(rows) >= 2 and rows[1]["ended"])
                self.assertEqual([log["executeIndex"] for log in logs], [1, 1])
                assert_quiet(self, job_id, seconds=1.5)
            finally:
                soft_delete(job_id)

    def test_sync_schedules_unregistered_handler(self):
        handler = "e2eUnregistered" + tag().replace("-", "")
        run_sql("INSERT INTO infra_job (name, status, handler_name, handler_param, cron_expression, retry_count, "
                "retry_interval, monitor_timeout, creator, create_time, updater, update_time, deleted) VALUES "
                f"('e2e 未登记', 1, {sql_string(handler)}, NULL, '* * * * * ?', 0, 0, 0, '1', NOW(), '1', NOW(), 0);")
        job_id = int(run_sql(f"SELECT id FROM infra_job WHERE handler_name = {sql_string(handler)};")[-1][0])
        try:
            time.sleep(1.5)
            self.assertEqual(job_logs(job_id), [], "直接写库开启的未登记处理器任务，对账不调度")
            self.assertEqual(call("POST", "/infra/job/sync"), ok(True))
            logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"])
            self.assertTrue(logs and logs[0]["ended"], "同步后等待首条任务执行完成超时")
            self.assertEqual((logs[0]["executeIndex"], logs[0]["status"]), (1, 2), "同步后按 Java 调度，到点写失败日志")
            self.assertEqual(logs[0]["result"], f"NoSuchBeanDefinitionException: No bean named '{handler}' available")
            # Java JobServiceImpl.deleteJob 同时撤销调度。直接改表仅用于清理失败现场。
            self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), ok(True))
            assert_quiet(self, job_id, seconds=2.0)
        finally:
            soft_delete(job_id)
