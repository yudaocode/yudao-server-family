"""定时任务调度进程（php think yudao:job，php/AGENTS.md 第 9 节）的 HTTP E2E：run.sh 把调度进程作为独立容器与 FPM、网关、
Channel 一起启动，每次执行由调度进程另起 yudao:job-run 进程写 infra_job_log。

覆盖：
- 自动调度：创建（开启）、暂停、恢复、删除经库对齐生效（YUDAO_JOB_RECONCILE_INTERVAL，run.sh 默认 250ms）；Cron 节拍；
  只触发一次的表达式只执行一次，不补触发错过的时刻。
- 手动触发：调度进程回执之后才返回 true；一条日志、execute_index 为 1、不重试；暂停的任务也能触发。
- 同一处理器并发：执行占着处理器时 Cron 触发跳过（调度进程日志有记录）、手动触发排队，不阻塞别的处理器与时钟；放行后排队的执行一次。
- 没有回执时结果未知：调度进程没在运行时「执行一次」「同步」返回 500 与「结果未知」的文案，命令没有订阅者、不写日志；调度进程被冻结
  （docker pause）时同样 500 与「结果未知」，解冻后它收到这条命令、照常执行一次——所以文案不能说失败，盲目重试会再执行一次。
  停止期间的写库在重启后按启动规则调度，不补触发。
- 停止：镜像默认的停止信号（PHP 镜像的 StopSignal 是 SIGQUIT，docker stop 发它）与显式 SIGTERM 都让容器以 0 退出，停止后不再执行。
- 同步：直接写库开启的未登记处理器任务，对账不调度，同步后按 Java 调度、到点写失败日志。

没有可以确定性失败的已登记处理器，Cron 重试（execute_index 递增、间隔）由 test_infra_job.JobExecutionTest 的同步用例、集成测试
JobExecutionTest 与单元测试覆盖。
"""

import contextlib
import datetime
import os
import subprocess
import time
import unittest

from e2e_support import RowLock, _docker, is_postgres, run_sql, sql_string, wait_blocked_update
from test_php_job import call, freed_handlers, job_body
from test_system_admin import ok, tag

SCHEDULER = os.environ.get("E2E_JOB_SCHEDULER_CONTAINER", "")
# 写库后到调度进程按库停止调度、且已开始的执行写出日志行的余量：run.sh 的对账间隔 250ms 加执行进程启动
SETTLE_SECONDS = 1.0
# app/framework/job/JobControlClient 的 TRIGGER_UNKNOWN_MESSAGE、SYNC_UNKNOWN_MESSAGE
TRIGGER_UNKNOWN_MESSAGE = "「执行一次」已发给调度进程，但没有收到确认，结果未知：任务可能已排队执行。请先查看调度日志，确认没有执行再重试，避免重复执行"
SYNC_UNKNOWN_MESSAGE = "「同步」已发给调度进程，但没有收到确认，结果未知。请确认调度进程正在运行后再同步（同步会按数据库重建各任务的调度）"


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


def scheduler_log():
    """调度进程容器的日志：应用日志写 stderr，docker logs 的 stdout 与 stderr 分开返回，两路都取。"""
    if not SCHEDULER:
        return ""
    environment = {k: v for k, v in os.environ.items() if k not in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")}
    result = subprocess.run(["docker", "--context", os.environ["E2E_DOCKER_CONTEXT"], "logs", SCHEDULER],
                            env=environment, capture_output=True, check=True, timeout=60)
    return (result.stdout + result.stderr).decode("utf-8", "replace")


def one_shot_cron(seconds_ahead):
    """只在 seconds_ahead 秒后的那一秒触发一次的表达式（服务按默认时区 Asia/Shanghai 换算 Cron）。"""
    zone = datetime.timezone(datetime.timedelta(hours=8))
    at = datetime.datetime.now(zone).replace(microsecond=0) + datetime.timedelta(seconds=seconds_ahead)
    return f"{at.second} {at.minute} {at.hour} {at.day} {at.month} ? {at.year}"


def stop_scheduler(signal=None):
    """停止调度进程容器并断言它自己以 0 退出（不是等到超时被 SIGKILL 的 137），返回 (退出码, 用时秒数)。signal 为 None 时
    用 docker stop（发镜像的 StopSignal，PHP 镜像是 SIGQUIT），否则 docker kill 发该信号后等容器退出。"""
    start = time.monotonic()
    if signal is None:
        _docker("stop", "-t", "30", SCHEDULER)
    else:
        _docker("kill", "--signal", signal, SCHEDULER)
        # 不用 docker wait（容器不退出时只靠 _docker 的 60 秒进程超时收场）：轮询到 30 秒为止，没退出按停止异常报告并强制
        # 停下，scheduler_stopped 的 finally 照常拉起
        deadline = start + 30
        while _docker("inspect", "-f", "{{.State.Running}}", SCHEDULER).strip() == "true":
            if time.monotonic() > deadline:
                _docker("kill", SCHEDULER)
                raise AssertionError(f"调度进程容器收到 {signal} 后 30 秒没有退出")
            time.sleep(0.2)
    elapsed = time.monotonic() - start
    code = int(_docker("inspect", "-f", "{{.State.ExitCode}}", SCHEDULER).strip())
    if code != 0 or elapsed >= 25:
        raise AssertionError(f"调度进程容器停止异常：退出码 {code}，用时 {elapsed:.1f} 秒（信号 {signal or '镜像默认'}）")
    return code, elapsed


def start_scheduler():
    """拉起调度进程容器并等到它能回执。"""
    _docker("start", SCHEDULER)
    deadline = time.monotonic() + 60
    while True:
        if call("POST", "/infra/job/sync") == ok(True):
            return
        if time.monotonic() > deadline:
            raise AssertionError("调度进程重启后没有回执")
        time.sleep(0.5)


@contextlib.contextmanager
def scheduler_stopped(signal=None):
    """停止调度进程容器（断言以 0 退出），期间不运行任何调度；结束时一定拉起并等到它能回执。停止本身出错（退出码不是 0、
    超时、docker 命令失败）时同样拉起，不把停着的调度进程留给后面的用例（复核 c75089e：原先停止在 try 之外）。"""
    try:
        stop_scheduler(signal)
        yield
    finally:
        start_scheduler()


@contextlib.contextmanager
def scheduler_paused():
    """冻结调度进程容器（docker pause，进程还在、连接不断，只是不运行），结束时解冻。"""
    _docker("pause", SCHEDULER)
    try:
        yield
    finally:
        _docker("unpause", SCHEDULER)


class JobScheduleTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        if not SCHEDULER:
            self.skipTest("没有调度进程容器（E2E_JOB_SCHEDULER_CONTAINER 为空）")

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
            self.assertEqual((logs[0]["executeIndex"], logs[0]["status"]), (1, 2), "同步后按 Java 调度，到点写失败日志")
            self.assertEqual(logs[0]["result"], f"NoSuchBeanDefinitionException: No bean named '{handler}' available")
        finally:
            soft_delete(job_id)
        assert_quiet(self, job_id, seconds=2.0)

    def test_same_handler_skip_and_manual_queue(self):
        # 一行过期的错误日志被另一个会话锁住：errorLogCleanJob 的 DELETE 阻塞在它上面，执行进程占着处理器
        marker = "e2e-job-" + tag()
        run_sql("INSERT INTO infra_api_error_log (trace_id, application_name, request_method, request_url, "
                "request_params, user_ip, user_agent, exception_time, exception_message, exception_root_cause_message, "
                "exception_stack_trace, exception_class_name, exception_file_name, exception_method_name, "
                "exception_line_number, process_status, create_time) VALUES "
                f"('', {sql_string(marker)}, '', '', '', '', '', '2000-01-01 00:00:00', '', '', '', '', '', '', 0, 0, "
                "'2000-01-01 00:00:00');")
        row_id = int(run_sql(f"SELECT id FROM infra_api_error_log WHERE application_name = {sql_string(marker)};")[-1][0])
        lock = RowLock("infra_api_error_log", row_id)
        released = False
        blocked_job = other_job = 0
        try:
            with freed_handlers("errorLogCleanJob", "accessLogCleanJob"):
                blocked_job = create_job(name="e2e 占用 " + tag(), handlerName="errorLogCleanJob",
                                         cronExpression="* * * * * ?")
                wait_blocked_update("infra_api_error_log", statement="DELETE FROM", holder=lock.connection)
                time.sleep(3.5)
                logs = job_logs(blocked_job)
                self.assertEqual([(log["executeIndex"], log["status"], log["ended"]) for log in logs], [(1, 0, False)],
                                 "执行占着处理器时 Cron 触发应跳过，只有一条进行中的日志")
                self.assertIn("跳过本次触发", scheduler_log())

                # 别的处理器不受影响：时钟与调度没有被占住的执行拖住
                other_job = create_job(name="e2e 其它 " + tag(), handlerName="accessLogCleanJob")
                self.assertEqual(call("PUT", "/infra/job/trigger", id=other_job), ok(True))
                done = wait_logs(other_job, lambda rows: len(rows) >= 1 and rows[0]["ended"])
                self.assertEqual([(log["executeIndex"], log["status"]) for log in done], [(1, 1)])

                # 同一处理器的手动触发排队：回执 true，但占用期间不开始
                self.assertEqual(call("PUT", "/infra/job/trigger", id=blocked_job), ok(True))
                time.sleep(0.5)
                self.assertEqual(len(job_logs(blocked_job)), 1, "手动触发应排队")

                # 暂停后放行：占用的执行成功结束，排队的手动触发随后执行一次（暂停不取消排队）
                self.assertEqual(call("PUT", "/infra/job/update-status", id=blocked_job, status=2), ok(True))
                lock.release()
                released = True
                logs = wait_logs(blocked_job, lambda rows: len(rows) >= 2 and all(r["ended"] for r in rows), timeout=20)
                self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1), (1, 1)])
                self.assertRegex(logs[0]["result"], r"^定时执行清理错误日志数量 \d+ 个$")
                assert_quiet(self, blocked_job, seconds=2.5)
        finally:
            if not released:
                lock.release()
            for job_id in (blocked_job, other_job):
                if job_id:
                    soft_delete(job_id)
            run_sql(f"DELETE FROM infra_api_error_log WHERE application_name = {sql_string(marker)};")


class JobSchedulerStoppedTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        if not SCHEDULER:
            self.skipTest("没有调度进程容器（E2E_JOB_SCHEDULER_CONTAINER 为空）")

    def test_trigger_and_sync_unknown_without_scheduler(self):
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 停止 " + tag())
            try:
                with scheduler_stopped():
                    trigger, sync = call("PUT", "/infra/job/trigger", id=job_id), call("POST", "/infra/job/sync")
                    self.assertEqual((trigger["code"], trigger["data"], trigger["msg"]), (500, None, TRIGGER_UNKNOWN_MESSAGE))
                    self.assertEqual((sync["code"], sync["data"], sync["msg"]), (500, None, SYNC_UNKNOWN_MESSAGE))
                    time.sleep(1.0)
                    self.assertEqual(job_logs(job_id), [], "调度进程没在运行时命令没有订阅者，不写日志，也不伪造成功")
                # 拉起之后「执行一次」恢复正常
                self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
                logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"])
                self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1)])
            finally:
                soft_delete(job_id)

    def test_writes_while_stopped_are_scheduled_on_restart(self):
        with freed_handlers("accessLogCleanJob"):
            with scheduler_stopped():
                job_id = create_job(name="e2e 停止期间 " + tag(), cronExpression="* * * * * ?")
                try:
                    time.sleep(3.0)
                    self.assertEqual(job_logs(job_id), [], "调度进程停止期间不触发")
                except BaseException:
                    soft_delete(job_id)
                    raise
            try:
                logs = wait_logs(job_id, lambda rows: len(rows) >= 2, timeout=20)
                self.assertGreaterEqual(len(logs), 2, "重启后按库里的任务调度")
                self.assertEqual(logs[0]["executeIndex"], 1)
                # 不补触发停止期间错过的时刻：第一条日志不早于重启
                self.assertEqual(self._past_logs(job_id), 0)
            finally:
                soft_delete(job_id)

    def test_trigger_unknown_while_frozen_still_executes(self):
        """调度进程活着但没有在期限内回执（冻结）：FPM 返回结果未知；解冻后调度进程收到这条命令并执行一次。"""
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 冻结 " + tag())
            try:
                with scheduler_paused():
                    start = time.monotonic()
                    response = call("PUT", "/infra/job/trigger", id=job_id)
                    elapsed = time.monotonic() - start
                    self.assertEqual((response["code"], response["data"], response["msg"]), (500, None, TRIGGER_UNKNOWN_MESSAGE))
                    self.assertTrue(2.5 <= elapsed < 6.0, f"等满 3 秒的回执期限，实际 {elapsed:.2f} 秒")
                    self.assertEqual(job_logs(job_id), [])
                logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"])
                self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1)],
                                 "没有回执的命令解冻后照常执行，结果未知不等于失败")
                assert_quiet(self, job_id, seconds=1.5)
            finally:
                soft_delete(job_id)

    def test_stop_signals_exit_zero(self):
        """镜像默认的停止信号与显式 SIGTERM：容器都以 0 退出（stop_scheduler 断言），停止期间不再执行，重启后恢复。"""
        stop_signal = _docker("inspect", "-f", "{{.Config.StopSignal}}", SCHEDULER).strip()
        self.assertEqual(stop_signal, "SIGQUIT", "PHP 镜像的默认停止信号")
        with freed_handlers("accessLogCleanJob"):
            job_id = create_job(name="e2e 停止信号 " + tag(), cronExpression="* * * * * ?")
            try:
                for signal in (None, "SIGTERM"):
                    wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[-1]["ended"])
                    with scheduler_stopped(signal):
                        count = len(job_logs(job_id))
                        time.sleep(2.5)
                        self.assertEqual(len(job_logs(job_id)), count, f"停止后（{signal or stop_signal}）不再执行")
                        self.assertTrue(all(row["ended"] for row in job_logs(job_id)), "停止前开始的执行都已结束")
                    log = scheduler_log()
                    self.assertIn("定时任务调度进程已停止", log)
            finally:
                soft_delete(job_id)

    @staticmethod
    def _past_logs(job_id):
        # 停止期间约 3 秒，每秒触发会错过 3 次；补触发会在重启瞬间一次写出多条同一秒的日志
        rows = run_sql(f"SELECT COUNT(*) FROM infra_job_log WHERE job_id = {job_id} GROUP BY begin_time "
                       "HAVING COUNT(*) > 1;")
        return len([r for r in rows if r and r[0].isdigit()])


if __name__ == "__main__":
    unittest.main()
