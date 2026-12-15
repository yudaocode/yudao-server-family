"""定时任务管理与执行日志（JobController、JobLogController：FPM 只写 infra_job，调度进程 yudao:job 按库对齐）。

与 e2e/go/test_infra_job.py 一起运行（共用用例里 PHP 的真实差异按 run_tests.py 的 EXCLUDED 排除），这里补 PHP
自己的写库细节；调度、手动触发、同步与停止的行为在 test_php_job_schedule.py：

- 处理器：PHP 登记 infra 的 jobLogCleanJob、accessLogCleanJob、errorLogCleanJob 与 system 的 tokenCleanJob、demoJob
  （php/AGENTS.md 第 9 节）。用例借用 infra 三个处理器的种子行（编号 25、26、27）：开始前把种子行逻辑删除，结束时恢复。
- 创建、修改、状态切换、删除只写库（调度进程按库对齐）：本模块断言库里的列，不断言调度结果。
- 「执行一次」与「同步」：这里只断言不需要调度进程的部分（校验与权限的先后）；经调度进程回执的成功与失败在 test_php_job_schedule.py。
- 同一处理器名的并发创建串行（MySQL 命名锁）：只有一个成功，其余报 1_001_001_001。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- JobServiceImpl：createJob（CRON → 处理器名唯一 → Bean 存在，插入后加入 Quartz，不再触发的表达式抛异常并回滚）、
  updateJob（CRON → 存在 → 只有开启可改 → Bean 存在，handlerParam 为 null 不改、monitorTimeout 为 null 写 0）、
  updateJobStatus、deleteJob、deleteJobList（先 selectByIds）、triggerJob（先校验存在）
- JobController#getJobNextTimes：任务不存在返回空列表，count 缺省 5
- JobLogMapper#selectPage：jobId、status 精确，handlerName 模糊，beginTime 起、endTime 止，编号倒序
"""

import contextlib
import threading
import unittest

from e2e_support import create_tenant, is_postgres, root_admin, run_sql, sql_string
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, tag

NOT_EXISTS = error(1_001_001_000, "定时任务不存在")
HANDLER_EXISTS = error(1_001_001_001, "定时任务的处理器已经存在")
STATUS_INVALID = error(1_001_001_002, "只允许修改为开启或者关闭状态")
STATUS_EQUALS = error(1_001_001_003, "定时任务已经处于该状态，无需修改")
ONLY_NORMAL = error(1_001_001_004, "只有开启状态的任务，才可以修改")
CRON_INVALID = error(1_001_001_005, "CRON 表达式不正确")
BEAN_NOT_EXISTS = error(1_001_001_006, "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写")

REGISTERED = ("accessLogCleanJob", "errorLogCleanJob", "jobLogCleanJob")
UNREGISTERED = "e2eNoSuchJob"  # 没有登记的处理器名（库里也没有任务用它）


def job_body(handler="accessLogCleanJob", **overrides):
    return {"name": "e2e 任务", "handlerName": handler, "handlerParam": "p", "cronExpression": "0 0 3 * * ?",
            "retryCount": 0, "retryInterval": 0, **overrides}


def call(method, path, payload=None, **query):
    return api(method, path, payload, query=query or None)


def db_row(job_id):
    rows = run_sql("SELECT name, status, handler_name, IFNULL(handler_param, 'NULL'), cron_expression, retry_count, "
                   "retry_interval, monitor_timeout, deleted + 0, IFNULL(creator, 'NULL'), IFNULL(updater, 'NULL') "
                   f"FROM infra_job WHERE id = {job_id};")
    return rows[-1] if rows else None


@contextlib.contextmanager
def freed_handlers(*names):
    """期间把这些处理器的种子行逻辑删除（处理器名唯一），之后恢复本次删除的行。"""
    listed = ", ".join(sql_string(name) for name in names)
    # 先清掉上一轮失败遗留的 e2e 行，再取种子行
    run_sql(f"UPDATE infra_job SET deleted = 1 WHERE handler_name IN ({listed}) AND name LIKE 'e2e%';")
    ids = [int(r[0]) for r in run_sql(
        f"SELECT id FROM infra_job WHERE handler_name IN ({listed}) AND deleted = 0;")]
    if ids:
        run_sql(f"UPDATE infra_job SET deleted = 1 WHERE id IN ({', '.join(map(str, ids))});")
    try:
        yield
    finally:
        run_sql(f"UPDATE infra_job SET deleted = 1 WHERE handler_name IN ({listed}) AND name LIKE 'e2e%';")
        if ids:
            run_sql(f"UPDATE infra_job SET deleted = 0 WHERE id IN ({', '.join(map(str, ids))});")


class JobWriteTest(unittest.TestCase):
    maxDiff = None

    def test_create_update_status_delete(self):
        with freed_handlers(*REGISTERED):
            # CRON 先于其它校验；处理器未登记；表达式合法但不再触发（过去的年份）按系统异常、不写库
            self.assertEqual(call("POST", "/infra/job/create", job_body(cronExpression="bad")), CRON_INVALID)
            self.assertEqual(call("POST", "/infra/job/create", job_body(UNREGISTERED)), BEAN_NOT_EXISTS)
            self.assertEqual(call("POST", "/infra/job/create", job_body(cronExpression="0 0 0 1 1 ? 2000")),
                             SYSTEM_ERROR)
            self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_job WHERE handler_name = 'accessLogCleanJob' "
                                     "AND deleted = 0;")[-1][0], "0")

            created = call("POST", "/infra/job/create", job_body())
            self.assertEqual(created["code"], 0, created)
            job_id = created["data"]
            # 直接以开启状态写入（Java 先 INIT、加入 Quartz 后改 NORMAL，终态相同）；monitorTimeout 缺省写 0
            got = call("GET", "/infra/job/get", id=job_id)["data"]
            self.assertIsInstance(got.pop("createTime"), int)
            self.assertEqual(got, {"id": job_id, "name": "e2e 任务", "status": 1, "handlerName": "accessLogCleanJob",
                                   "handlerParam": "p", "cronExpression": "0 0 3 * * ?", "retryCount": 0,
                                   "retryInterval": 0, "monitorTimeout": 0})
            creator = str(root_admin()["user_id"])
            self.assertEqual(db_row(job_id)[9:], [creator, creator])
            self.assertEqual(call("GET", "/infra/job/get", id=999_999_999), ok(None))
            # 同处理器名；另一个已登记的处理器可以建
            self.assertEqual(call("POST", "/infra/job/create", job_body()), HANDLER_EXISTS)
            other = call("POST", "/infra/job/create", job_body("errorLogCleanJob", monitorTimeout=1000))["data"]
            self.assertEqual(call("GET", "/infra/job/get", id=other)["data"]["monitorTimeout"], 1000)

            # 修改：handlerParam 为 null 不改，monitorTimeout 为 null 写 0
            self.assertEqual(call("PUT", "/infra/job/update", job_body(
                id=job_id, name="改名", handlerParam=None, cronExpression="0 30 4 * * ?", retryCount=2,
                retryInterval=500, monitorTimeout=None)), ok(True))
            row = db_row(job_id)
            self.assertEqual(row[:8], ["改名", "1", "accessLogCleanJob", "p", "0 30 4 * * ?", "2", "500", "0"])
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, cronExpression="bad")), CRON_INVALID)
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=999_999_999)), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update", job_body()), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, handlerName=UNREGISTERED)),
                             BEAN_NOT_EXISTS)
            # 改成其它任务在用的处理器名：报处理器已存在（Java 不校验，与 Go、Rust 相同）；不再触发的表达式按系统异常
            self.assertEqual(call("PUT", "/infra/job/update", job_body("errorLogCleanJob", id=job_id)), HANDLER_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, cronExpression="0 0 0 1 1 ? 2000")),
                             SYSTEM_ERROR)
            self.assertEqual(db_row(job_id)[4], "0 30 4 * * ?")
            # 空闲的已登记处理器可以改过去
            self.assertEqual(call("PUT", "/infra/job/update", job_body("jobLogCleanJob", id=job_id)), ok(True))
            self.assertEqual(db_row(job_id)[2], "jobLogCleanJob")

            # 状态切换：只写 infra_job，调度进程按库对齐
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=3), STATUS_INVALID)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), STATUS_EQUALS)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=999_999_999, status=2), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id), error(400, "请求参数缺失:status"))
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
            self.assertEqual(db_row(job_id)[1], "2")
            self.assertEqual(call("PUT", "/infra/job/update", job_body("jobLogCleanJob", id=job_id)), ONLY_NORMAL)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), ok(True))

            # 分页：名称、处理器名模糊，状态精确，编号倒序
            page = call("GET", "/infra/job/page", pageNo=1, pageSize=10, name="e2e 任", handlerName="jobLogClean",
                        status=1)["data"]
            self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [job_id]))
            self.assertEqual(call("GET", "/infra/job/page", pageNo=1, pageSize=10, handlerName="LogClean",
                                  status=2)["data"], {"list": [], "total": 0})
            ids = [item["id"] for item in call("GET", "/infra/job/page", pageNo=1, pageSize=100)["data"]["list"]]
            self.assertEqual(ids, sorted(ids, reverse=True))

            # 下次触发时间：每天 04:30，缺省 5 个；任务不存在为空列表；负数、超过上限为系统异常
            times = call("GET", "/infra/job/get_next_times", id=job_id)["data"]
            self.assertEqual(len(times), 5)
            self.assertEqual({b - a for a, b in zip(times, times[1:])}, {86_400_000})
            self.assertEqual(len(call("GET", "/infra/job/get_next_times", id=job_id, count=2)["data"]), 2)
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=job_id, count=0), ok([]))
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=job_id, count=-1), SYSTEM_ERROR)
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=job_id, count=10_001), SYSTEM_ERROR)
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=999_999_999), ok([]))
            self.assertEqual(call("GET", "/infra/job/get_next_times"), error(400, "请求参数缺失:id"))

            # 删除：逻辑删除并写 updater；删除后处理器名可再用；批量删除不校验存在，空集合为系统异常
            self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), ok(True))
            self.assertEqual(db_row(job_id)[8:], ["1", creator, creator])
            self.assertEqual(call("GET", "/infra/job/get", id=job_id), ok(None))
            self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), NOT_EXISTS)
            again = call("POST", "/infra/job/create", job_body("jobLogCleanJob"))["data"]
            self.assertEqual(call("DELETE", "/infra/job/delete-list", ids=f"{again},{other},999999999"), ok(True))
            self.assertEqual(db_row(again)[8], "1")
            self.assertEqual(db_row(other)[8], "1")
            self.assertEqual(call("DELETE", "/infra/job/delete-list", ids=""), SYSTEM_ERROR)

    def test_negative_explicit_id_rolls_back(self):
        if is_postgres():
            self.skipTest("PostgreSQL 上请求体的 id 不生效（序列覆盖，同 Java），见 test_php_review_fixes.ExplicitIdTest")
        # Java createJob 有事务：负数编号插入后回填生成键越界，异常随之回滚、不留行（同 Go 第 13 节）
        with freed_handlers("accessLogCleanJob"):
            job_id = -(700_000 + int(tag(), 16) % 100_000)
            self.assertEqual(call("POST", "/infra/job/create", job_body(id=job_id)), SYSTEM_ERROR)
            self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_job WHERE id = {job_id};")[-1][0], "0")
            created = call("POST", "/infra/job/create", job_body())
            self.assertEqual(created["code"], 0, created)

    def test_explicit_id_written(self):
        if is_postgres():
            self.skipTest("PostgreSQL 上请求体的 id 不生效（序列覆盖，同 Java），见 test_php_review_fixes.ExplicitIdTest")
        with freed_handlers("accessLogCleanJob", "jobLogCleanJob"):
            job_id = 880_000 + int(tag(), 16) % 100_000
            self.assertEqual(call("POST", "/infra/job/create", job_body(id=job_id)), ok(job_id))
            self.assertEqual(db_row(job_id)[2], "accessLogCleanJob")
            self.assertEqual(call("POST", "/infra/job/create", job_body("jobLogCleanJob", id=job_id)),
                             SYSTEM_ERROR)  # 主键冲突

    def test_concurrent_create_same_handler(self):
        # 8 个创建同时到达：只有一个成功，其余报处理器已存在，库里只留一个使用该处理器名的有效任务
        with freed_handlers("errorLogCleanJob"):
            barrier = threading.Barrier(8)
            results = []

            def create(i):
                barrier.wait()
                results.append(call("POST", "/infra/job/create", job_body("errorLogCleanJob", name=f"e2e 并发 {i}")))

            threads = [threading.Thread(target=create, args=(i,)) for i in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            self.assertEqual(len(results), 8, results)
            self.assertEqual(len([r for r in results if r["code"] == 0]), 1, results)
            self.assertTrue(all(r == HANDLER_EXISTS for r in results if r["code"] != 0), results)
            self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_job WHERE handler_name = 'errorLogCleanJob' "
                                     "AND deleted = 0;")[-1][0], "1")


class JobTriggerSyncTest(unittest.TestCase):
    maxDiff = None

    def test_trigger_validation_before_scheduler(self):
        # 先校验参数与任务存在，再经调度进程回执（成功与调度进程不可用的分支在 test_php_job_schedule.py）
        before = run_sql("SELECT COUNT(*) FROM infra_job_log WHERE job_id = 999999999;")[-1][0]
        self.assertEqual(call("PUT", "/infra/job/trigger", id=999_999_999), NOT_EXISTS)
        self.assertEqual(call("PUT", "/infra/job/trigger"), error(400, "请求参数缺失:id"))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_job_log WHERE job_id = 999999999;")[-1][0], before)

    def test_permissions(self):
        tenant_id = create_tenant("e2e-phpjob-" + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:job:query"])
        token = login_token(tenant_id, username, password)

        def as_user(method, path, payload=None, **query):
            return api(method, path, payload, token, tenant_id, query or None)

        # 校验先于权限；权限先于存在与调度进程
        self.assertEqual(as_user("POST", "/infra/job/create", job_body(name="")), invalid("任务名称不能为空"))
        self.assertEqual(as_user("POST", "/infra/job/create", job_body()), FORBIDDEN)
        self.assertEqual(as_user("PUT", "/infra/job/trigger", id=27), FORBIDDEN)
        self.assertEqual(as_user("POST", "/infra/job/sync"), FORBIDDEN)
        self.assertEqual(as_user("PUT", "/infra/job/update-status", id=27, status=2), FORBIDDEN)
        self.assertEqual(as_user("DELETE", "/infra/job/delete", id=27), FORBIDDEN)
        self.assertEqual(as_user("GET", "/infra/job/get", id=27)["data"]["handlerName"], "jobLogCleanJob")
        self.assertEqual(as_user("GET", "/infra/job-log/page", pageNo=1, pageSize=1)["code"], 0)
        self.assertEqual(as_user("GET", "/infra/job/get_next_times", id=27)["code"], 0)


class JobLogTest(unittest.TestCase):
    maxDiff = None

    def test_get_and_page(self):
        mark = "e2eLog" + tag()
        job_id = 910_000_000 + int(tag(), 16)

        def insert(index, begin, end, status, result, handler=mark):
            end_sql = "NULL" if end is None else sql_string(end)
            result_sql = "NULL" if result is None else sql_string(result)
            duration = "NULL" if end is None else "1500"
            return int(run_sql(
                "INSERT INTO infra_job_log (job_id, handler_name, handler_param, execute_index, begin_time, end_time, "
                f"duration, status, result) VALUES ({job_id}, {sql_string(handler)}, NULL, {index}, "
                f"{sql_string(begin)}, {end_sql}, {duration}, {status}, {result_sql}); SELECT LAST_INSERT_ID();")[-1][0])

        first = insert(1, "2030-01-02 03:04:05", "2030-01-02 03:04:07", 2, "boom")
        second = insert(2, "2030-01-02 03:05:00", "2030-01-02 03:05:01", 1, "定时执行清理定时任务日志数量 0 个")
        running = insert(1, "2030-01-03 00:00:00", None, 0, None)
        try:
            got = call("GET", "/infra/job-log/get", id=first)["data"]
            self.assertEqual({k: v for k, v in got.items() if k not in ("createTime", "beginTime", "endTime")},
                             {"id": first, "jobId": job_id, "handlerName": mark, "handlerParam": None,
                              "executeIndex": 1, "duration": 1500, "status": 2, "result": "boom"})
            self.assertEqual(got["endTime"] - got["beginTime"], 2000)
            self.assertIsInstance(got["createTime"], int)
            self.assertEqual(call("GET", "/infra/job-log/get", id=999_999_999), ok(None))
            self.assertEqual(call("GET", "/infra/job-log/get"), error(400, "请求参数缺失:id"))
            # 未结束的日志：endTime、duration 为 null
            open_log = call("GET", "/infra/job-log/get", id=running)["data"]
            self.assertEqual((open_log["endTime"], open_log["duration"], open_log["status"], open_log["result"]),
                             (None, None, 0, None))

            def ids(**query):
                page = call("GET", "/infra/job-log/page", pageNo=1, pageSize=10, jobId=job_id, **query)["data"]
                self.assertEqual(page["total"], len(page["list"]))
                return [item["id"] for item in page["list"]]

            self.assertEqual(ids(), [running, second, first])  # 编号倒序
            self.assertEqual(ids(status=1), [second])
            self.assertEqual(ids(handlerName=mark[2:]), [running, second, first])
            self.assertEqual(ids(handlerName="noSuchHandler"), [])
            # beginTime 起（begin_time >=）、endTime 止（end_time <=，未结束的日志 end_time 为 NULL 不满足）
            self.assertEqual(ids(beginTime="2030-01-02 03:05:00"), [running, second])
            self.assertEqual(ids(endTime="2030-01-02 03:04:07"), [first])
            self.assertEqual(ids(beginTime="2030-01-02 03:04:06", endTime="2030-01-02 03:05:01"), [second])
            # 日期绑定：全是空白按 null，有文本时不去空白，格式不对为 400
            self.assertEqual(ids(beginTime="　"), [running, second, first])
            self.assertEqual(call("GET", "/infra/job-log/page", pageNo=1, pageSize=1, beginTime="bad")["code"], 400)
            self.assertEqual(call("GET", "/infra/job-log/page", pageNo=0, pageSize=10), invalid("页码最小值为 1"))
        finally:
            run_sql(f"DELETE FROM infra_job_log WHERE job_id = {job_id};")


if __name__ == "__main__":
    unittest.main()
