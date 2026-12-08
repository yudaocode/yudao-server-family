"""Infra 定时任务与执行日志的 HTTP E2E（主实例，本地调度模式，go/AGENTS.md 第 9 节）：增删改查与校验顺序、状态切换、
「执行一次」与重试的执行日志、「同步」、下次触发时间、执行日志查询，以及启动时不调度处理器未登记的种子任务。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- JobController（权限 infra:job:create/update/delete/trigger/query；sync 用 infra:job:create；get_next_times 的 count 缺省 5）
- JobServiceImpl（创建：CRON → 处理器名唯一 → Bean 存在；修改：CRON → 存在 → 只有开启可改 → Bean 存在；
  updateJobStatus 只接受开启、暂停且与当前不同；deleteJobList 先 selectByIds）、JobSaveReqVO 的校验文案
- JobHandlerInvoker（每次尝试一条日志，execute_index 从 1 递增，失败按重试次数与间隔重试；手动触发不重试；
  结果取根因信息，getBean 失败为 NoSuchBeanDefinitionException）、JobLogServiceImpl、JobLogMapper#selectPage
- DemoJob（@TenantJob：每个未删除的租户一项「用户数量：N」）
- 有意差异（go/AGENTS.md 第 13 节）：启动时跳过处理器未登记的开启任务；修改处理器名时校验唯一；表达式不再触发时
  按系统异常不写库；get_next_times 的 count 上限 10000；同一处理器名的并发创建串行（Java 的 JobKey 是处理器名，
  并发时后到的在 Quartz 加入调度时失败并回滚）
- 并发与中断（JobConcurrencyTest）：同一处理器名的并发创建与改名只有一个成功；暂停、删除在写库阻塞时客户端断开，
  写库照常提交、调度随之停止（另一个 MySQL 会话的行锁控制时序）；删除，以及直接写库删除后「同步」，取消已排队
  未开始的「执行一次」（重试等待占着处理器，不占连接）。
"""

import contextlib
import datetime
import json
import re
import socket
import threading
import time
import unittest
import urllib.parse
import zoneinfo

from e2e_support import create_tenant, env, is_postgres, request, root_admin, run_sql, server_env, sql_string
from test_auth_login import UNAUTHORIZED, bearer, tenant_headers
from test_system_admin import (FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok,
                               root_token, tag)

NOT_EXISTS = error(1_001_001_000, "定时任务不存在")
HANDLER_EXISTS = error(1_001_001_001, "定时任务的处理器已经存在")
STATUS_INVALID = error(1_001_001_002, "只允许修改为开启或者关闭状态")
STATUS_EQUALS = error(1_001_001_003, "定时任务已经处于该状态，无需修改")
ONLY_NORMAL = error(1_001_001_004, "只有开启状态的任务，才可以修改")
CRON_INVALID = error(1_001_001_005, "CRON 表达式不正确")
BEAN_NOT_EXISTS = error(1_001_001_006, "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写")

DEMO_JOB_ID = 33  # 种子：demoJob，暂停
CLEAN_JOB_ID = 27  # 种子：jobLogCleanJob，暂停
SEED_UNKNOWN = ("ai2IndexJob", "ai2FileCleanupJob", "ai2WorkflowDatasetJob", "cmsCensusDispatchJob")  # 种子中开启的
# 服务换算 Cron 的时区：--server-env YUDAO_TIME_ZONE，未设置时为服务默认的 Asia/Shanghai
SERVER_ZONE = zoneinfo.ZoneInfo(server_env().get("YUDAO_TIME_ZONE") or "Asia/Shanghai")


def job_body(**overrides):
    return {"name": "e2e 任务", "handlerName": "tokenCleanJob", "handlerParam": "p", "cronExpression": "0 0 3 * * ?",
            "retryCount": 0, "retryInterval": 0, **overrides}


def call(method, path, payload=None, **query):
    return api(method, path, payload, tenant_id=root_admin()["tenant_id"], query=query or None)


def count(sql):
    return int(run_sql(sql)[-1][0])


def insert_job(handler_name, status, cron, retry_count=0, retry_interval=0):
    return int(run_sql(
        "INSERT INTO infra_job (name, status, handler_name, handler_param, cron_expression, retry_count, retry_interval, "
        f"monitor_timeout) VALUES ('e2e 直接写库', {status}, {sql_string(handler_name)}, NULL, {sql_string(cron)}, "
        f"{retry_count}, {retry_interval}, 0); SELECT LAST_INSERT_ID();")[-1][0])


def job_logs(job_id):
    rows = run_sql("SELECT id, execute_index, status, IFNULL(HEX(result), 'NULL'), IFNULL(handler_param, 'NULL'), "
                   f"end_time IS NOT NULL, duration >= 0 FROM infra_job_log WHERE job_id = {job_id} ORDER BY id;")
    return [{"id": int(r[0]), "executeIndex": int(r[1]), "status": int(r[2]),
             "result": None if r[3] == "NULL" else bytes.fromhex(r[3]).decode("utf-8"),
             "handlerParam": None if r[4] == "NULL" else r[4], "ended": r[5] == "1", "durationOk": r[6] == "1"}
            for r in rows]


def wait_logs(job_id, predicate, timeout=15):
    deadline = time.time() + timeout
    while True:
        logs = job_logs(job_id)
        if predicate(logs) or time.time() > deadline:
            return logs
        time.sleep(0.2)


def soft_delete(job_id):
    run_sql(f"UPDATE infra_job SET deleted = 1 WHERE id = {job_id};")


@contextlib.contextmanager
def paused_seeds():
    """期间暂停处理器未登记的开启种子任务；之后直接写库改回开启（不同步，调度保持停止，与启动后一致）。"""
    seeds = ", ".join(sql_string(name) for name in SEED_UNKNOWN)
    run_sql(f"UPDATE infra_job SET status = 2 WHERE handler_name IN ({seeds}) AND status = 1 AND deleted = 0;")
    try:
        yield
    finally:
        run_sql(f"UPDATE infra_job SET status = 1 WHERE handler_name IN ({seeds}) AND deleted = 0;")


class RowLock:
    """另一个 MySQL 会话锁住一行，直到 release：KILL 该会话，事务回滚、行锁释放。

    拿到行锁后再取一把命名锁作为「已持锁」的信号，IS_USED_LOCK 同时给出该会话的连接编号。
    """

    def __init__(self, table, row_id, lock_sql=None):
        self.name = "e2e_job_hold_" + tag()
        lock_sql = lock_sql or f"SELECT id FROM {table} WHERE id = {row_id} FOR UPDATE"
        sql = f"BEGIN; {lock_sql}; DO GET_LOCK('{self.name}', 0); DO SLEEP(50); COMMIT;"
        self.thread = threading.Thread(target=self._run, args=(sql,), daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 30
        while True:
            holder = run_sql(f"SELECT IFNULL(IS_USED_LOCK('{self.name}'), 0);")[-1][0]
            if holder != "0":
                self.connection = int(holder)
                return
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise AssertionError("后台会话没有拿到行锁")
            time.sleep(0.05)

    @staticmethod
    def _run(sql):
        try:
            run_sql(sql)
        except Exception:  # release 时 KILL 了该会话
            pass

    def release(self):
        run_sql(f"KILL {self.connection};")
        self.thread.join(timeout=60)


def wait_blocked_update(table, timeout=30, statement="UPDATE"):
    """等到有请求的 UPDATE（或 statement 指定的 INSERT INTO）阻塞在该表（另一个会话持有行锁、间隙锁或表锁）。"""
    deadline = time.monotonic() + timeout
    if is_postgres():
        sql = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
               f"AND wait_event_type = 'Lock' AND query LIKE '{statement} \"{table}\"%';")
    else:
        sql = ("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
               f"AND INFO LIKE '{statement} `{table}`%';")
    while count(sql) == 0:
        if time.monotonic() > deadline:
            raise AssertionError(f"请求没有阻塞在 {table} 的写库")
        time.sleep(0.05)


def one_shot_cron(seconds_ahead):
    """只在 seconds_ahead 秒后的那一秒触发一次的表达式（服务按默认时区 Asia/Shanghai 换算 Cron），及该时刻。"""
    at = datetime.datetime.now(SERVER_ZONE).replace(microsecond=0) + datetime.timedelta(seconds=seconds_ahead)
    return f"{at.second} {at.minute} {at.hour} {at.day} {at.month} ? {at.year}", at


def sleep_until(at):
    time.sleep(max(0.0, (at - datetime.datetime.now(SERVER_ZONE)).total_seconds()))


def send_request(method, path, query):
    """以根管理员发出管理接口请求、不读响应，返回连接（调用方关闭即断开，服务端的请求 ctx 随之取消）。"""
    base = urllib.parse.urlsplit(env("E2E_BASE_URL"))
    headers = {**bearer(root_token(), root_admin()["tenant_id"]), "Host": base.netloc, "Content-Length": "0"}
    target = base.path.rstrip("/") + "/admin-api" + path + "?" + urllib.parse.urlencode(query)
    sock = socket.create_connection((base.hostname, base.port), timeout=10)
    head = f"{method} {target} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    sock.sendall(head.encode("utf-8"))
    return sock


class JobCrudTest(unittest.TestCase):
    maxDiff = None

    def test_create_get_update_status_delete(self):
        # 表达式合法但不再触发（过去的年份）：Quartz 加入调度时抛异常，按系统异常、不写库
        self.assertEqual(call("POST", "/infra/job/create", job_body(cronExpression="0 0 0 1 1 ? 2000")), SYSTEM_ERROR)
        self.assertEqual(count("SELECT COUNT(*) FROM infra_job WHERE handler_name = 'tokenCleanJob' AND deleted = 0;"),
                         0)
        created = call("POST", "/infra/job/create", job_body())
        self.assertEqual(created["code"], 0, created)
        job_id = created["data"]
        try:
            got = call("GET", "/infra/job/get", id=job_id)["data"]
            self.assertIsInstance(got.pop("createTime"), int)
            self.assertEqual(got, {"id": job_id, "name": "e2e 任务", "status": 1, "handlerName": "tokenCleanJob",
                                   "handlerParam": "p", "cronExpression": "0 0 3 * * ?", "retryCount": 0,
                                   "retryInterval": 0, "monitorTimeout": 0})
            self.assertEqual(call("GET", "/infra/job/get", id=999_999_999), ok(None))
            self.assertEqual(run_sql(f"SELECT creator FROM infra_job WHERE id = {job_id};")[-1][0],
                             str(root_admin()["user_id"]))

            # 处理器名唯一、Bean 存在、CRON 合法（CRON 先于其它校验）
            self.assertEqual(call("POST", "/infra/job/create", job_body()), HANDLER_EXISTS)
            self.assertEqual(call("POST", "/infra/job/create", job_body(cronExpression="bad")), CRON_INVALID)
            self.assertEqual(call("POST", "/infra/job/create", job_body(handlerName="e2eNoSuch" + tag())),
                             BEAN_NOT_EXISTS)

            # 修改：handlerParam 为 null 不改，monitorTimeout 为 null 写 0
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, name="改名", handlerParam=None,
                                                                       cronExpression="0 30 4 * * ?", retryCount=2,
                                                                       retryInterval=500, monitorTimeout=None)),
                             ok(True))
            got = call("GET", "/infra/job/get", id=job_id)["data"]
            self.assertEqual((got["name"], got["handlerParam"], got["cronExpression"], got["retryCount"],
                              got["retryInterval"], got["monitorTimeout"]), ("改名", "p", "0 30 4 * * ?", 2, 500, 0))
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, cronExpression="bad")), CRON_INVALID)
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=999_999_999)), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update", job_body()), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, handlerName="e2eNoSuch" + tag())),
                             BEAN_NOT_EXISTS)
            # 改成其它任务在用的处理器名（种子 demoJob）：与 Rust 相同报处理器已存在
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, handlerName="demoJob")),
                             HANDLER_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update",
                                  job_body(id=job_id, cronExpression="0 0 0 1 1 ? 2000")), SYSTEM_ERROR)

            # 状态切换
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=3), STATUS_INVALID)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), STATUS_EQUALS)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=999_999_999, status=2), NOT_EXISTS)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id), error(400, "请求参数缺失:status"))
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
            self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id)), ONLY_NORMAL)
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), ok(True))

            # 分页：名称、处理器名模糊，状态精确，编号倒序
            page = call("GET", "/infra/job/page", pageNo=1, pageSize=10, name="改", handlerName="tokenClean",
                        status=1)["data"]
            self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [job_id]))
            self.assertEqual(call("GET", "/infra/job/page", pageNo=1, pageSize=10, handlerName="tokenClean",
                                  status=2)["data"], {"list": [], "total": 0})
            seeds = call("GET", "/infra/job/page", pageNo=1, pageSize=100)["data"]["list"]
            ids = [item["id"] for item in seeds]
            self.assertEqual(ids, sorted(ids, reverse=True))

            # 下次触发时间：每天 04:30，缺省 5 个
            times = call("GET", "/infra/job/get_next_times", id=job_id)["data"]
            self.assertEqual(len(times), 5)
            self.assertEqual({b - a for a, b in zip(times, times[1:])}, {86_400_000})
            self.assertEqual(len(call("GET", "/infra/job/get_next_times", id=job_id, count=2)["data"]), 2)
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=job_id, count=0), ok([]))
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=job_id, count=-1), SYSTEM_ERROR)
            self.assertEqual(call("GET", "/infra/job/get_next_times", id=999_999_999), ok([]))
            self.assertEqual(call("GET", "/infra/job/get_next_times"), error(400, "请求参数缺失:id"))

            # 删除：逻辑删除并写 updater；删除后处理器名可再用
            self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), ok(True))
            self.assertEqual(run_sql(f"SELECT deleted + 0, updater FROM infra_job WHERE id = {job_id};")[-1],
                             ["1", str(root_admin()["user_id"])])
            self.assertEqual(call("GET", "/infra/job/get", id=job_id), ok(None))
            self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), NOT_EXISTS)
            again = call("POST", "/infra/job/create", job_body())["data"]
            self.assertEqual(call("DELETE", "/infra/job/delete-list", ids=f"{again},999999999"), ok(True))
            self.assertEqual(count(f"SELECT deleted + 0 FROM infra_job WHERE id = {again};"), 1)
            self.assertEqual(call("DELETE", "/infra/job/delete-list", ids=""), SYSTEM_ERROR)
        finally:
            run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")

    def test_negative_explicit_id_rolls_back(self):
        # Java createJob 有事务：负数编号插入后 Connector/J 按无符号回填生成键、MyBatis 取 Long 越界（与部门等创建
        # 相同，test_system_explicit_id.py），异常随之回滚，不留行；部门等创建没有事务、行保留
        run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
        job_id = -(700_000 + int(tag(), 16) % 100_000)
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功，负数编号不生效、照常创建
            created = call("POST", "/infra/job/create", job_body(id=job_id))
            try:
                self.assertEqual(created["code"], 0, created)
                self.assertGreater(created["data"], 0)
                self.assertEqual(count(f"SELECT COUNT(*) FROM infra_job WHERE id = {job_id};"), 0)
            finally:
                run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
            return
        self.assertEqual(call("POST", "/infra/job/create", job_body(id=job_id)), SYSTEM_ERROR)
        # 不再触发的表达式同样先在插入处失败（Java 先插入、再加入 Quartz）
        self.assertEqual(call("POST", "/infra/job/create", job_body(id=job_id, cronExpression="0 0 0 1 1 ? 2000")),
                         SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM infra_job WHERE id = {job_id};"), 0)
        # 没有留下占用处理器名的行：同一处理器名随后照常创建
        created = call("POST", "/infra/job/create", job_body())
        try:
            self.assertEqual(created["code"], 0, created)
            self.assertGreater(created["data"], 0)
        finally:
            run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")

    def test_field_validation(self):
        cases = (
            (job_body(name=""), "任务名称不能为空"),
            (job_body(handlerName=""), "处理器的名字不能为空"),
            (job_body(cronExpression=""), "CRON 表达式不能为空"),
            (job_body(retryCount=None), "重试次数不能为空"),
            (job_body(retryInterval=None), "重试间隔不能为空"),
        )
        for payload, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(call("POST", "/infra/job/create", payload), invalid(msg))
        self.assertEqual(call("PUT", "/infra/job/trigger", id=999_999_999), NOT_EXISTS)
        self.assertEqual(call("GET", "/infra/job-log/get", id=999_999_999), ok(None))


class JobPermissionTest(unittest.TestCase):
    maxDiff = None

    def test_validation_before_permission(self):
        tenant_id = create_tenant("e2e-job-" + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:job:query"])
        token = login_token(tenant_id, username, password)
        self.assertEqual(api("POST", "/infra/job/create", job_body(name=""), token, tenant_id), invalid("任务名称不能为空"))
        self.assertEqual(api("POST", "/infra/job/create", job_body(), token, tenant_id), FORBIDDEN)
        self.assertEqual(api("POST", "/infra/job/sync", token=token, tenant_id=tenant_id), FORBIDDEN)
        self.assertEqual(api("PUT", "/infra/job/trigger", token=token, tenant_id=tenant_id, query={"id": DEMO_JOB_ID}),
                         FORBIDDEN)
        self.assertEqual(api("GET", "/infra/job/get", token=token, tenant_id=tenant_id,
                             query={"id": DEMO_JOB_ID})["data"]["handlerName"], "demoJob")
        self.assertEqual(request("GET", "/admin-api/infra/job/page?pageNo=1&pageSize=10", headers=tenant_headers()),
                         UNAUTHORIZED)


class JobExecutionTest(unittest.TestCase):
    maxDiff = None

    def test_trigger_demo_job(self):
        # 种子 demoJob 是暂停的：「执行一次」照样执行，写一条成功日志
        before = {log["id"] for log in job_logs(DEMO_JOB_ID)}
        self.assertEqual(call("PUT", "/infra/job/trigger", id=DEMO_JOB_ID), ok(True))
        logs = wait_logs(DEMO_JOB_ID, lambda rows: any(r["id"] not in before and r["ended"] for r in rows))
        new = [log for log in logs if log["id"] not in before]
        self.assertEqual(len(new), 1, logs)
        log = new[0]
        self.assertEqual((log["executeIndex"], log["status"], log["handlerParam"], log["durationOk"]), (1, 1, "", True))
        tenants = [int(r[0]) for r in run_sql("SELECT id FROM system_tenant WHERE deleted = 0 ORDER BY id;")]
        expected = {}
        for tenant_id in tenants:
            users = count(f"SELECT COUNT(*) FROM system_users WHERE tenant_id = {tenant_id} AND deleted = 0;")
            expected[str(tenant_id)] = f"用户数量：{users}"
        self.assertEqual(json.loads(log["result"]), expected)

        got = call("GET", "/infra/job-log/get", id=log["id"])["data"]
        self.assertEqual((got["jobId"], got["handlerName"], got["executeIndex"], got["status"], got["handlerParam"]),
                         (DEMO_JOB_ID, "demoJob", 1, 1, ""))
        self.assertGreaterEqual(got["endTime"], got["beginTime"])
        self.assertEqual(json.loads(got["result"]), expected)

        # 执行日志分页：任务编号、处理器名模糊、状态精确，开始时间 >=、结束时间 <=，编号倒序
        page = call("GET", "/infra/job-log/page", pageNo=1, pageSize=100, jobId=DEMO_JOB_ID, handlerName="demo",
                    status=1, beginTime="2000-01-01 00:00:00", endTime="2999-01-01 00:00:00")["data"]
        self.assertIn(log["id"], [item["id"] for item in page["list"]])
        ids = [item["id"] for item in page["list"]]
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertEqual(call("GET", "/infra/job-log/page", pageNo=1, pageSize=10, jobId=DEMO_JOB_ID,
                              beginTime="2999-01-01 00:00:00")["data"], {"list": [], "total": 0})
        self.assertEqual(call("GET", "/infra/job-log/page", pageNo=1, pageSize=10, jobId=DEMO_JOB_ID,
                              status=2)["data"]["total"], 0)
        self.assertEqual(call("GET", "/infra/job-log/page", pageNo=1, pageSize=10, beginTime="bad")["code"], 400)

    def test_job_log_date_binding(self):
        # 执行日志分页的 beginTime/endTime（@DateTimeFormat yyyy-MM-dd HH:mm:ss，格式不对时回退 ISO
        # LocalDateTime.parse），按 Spring 6.2.19 DataBinder 实跑（web/testdata/datetime_format_probe.tsv）：
        # 全是 Character.isWhitespace 空白的为 null（全角空格算，不间断空格不算），有文本时不去首尾空白，
        # ISO 回退的 T 不区分大小写、秒可省略，主格式不接受小数秒
        def page(**query):
            return call("GET", "/infra/job-log/page", pageNo=1, pageSize=1, jobId=DEMO_JOB_ID, **query)

        def type_error(value):
            return invalid("Failed to convert property value of type 'java.lang.String' to required type "
                           "'java.time.LocalDateTime' for property 'beginTime'; Failed to convert from type "
                           "[java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat "
                           f"java.time.LocalDateTime] for value [{value}]")

        total = page()["data"]["total"]
        for value in ("2000-01-01t00:00:00", "2000-01-01T00:00", "2000-01-01T00:00:00.123456789", "\u3000", " \t"):
            with self.subTest(value=value):
                self.assertEqual(page(beginTime=value)["data"]["total"], total)
        self.assertEqual(page(beginTime="2999-01-01t00:00")["data"], {"list": [], "total": 0})
        for value in (" 2000-01-01 00:00:00", "2000-01-01 00:00:00\u3000", "2000-01-01 00:00:00.1", "2000-01-01 00:00",
                      "2026-02-29T00:00", "2000-01-01T00:00:00.1234567891", "\u00a0", "\ufeff"):
            with self.subTest(value=value):
                self.assertEqual(page(beginTime=value), type_error(value))

    def test_trigger_job_log_clean(self):
        # 种子 jobLogCleanJob（暂停）：物理删除创建时间早于 14 天前的执行日志，结果照 Java 的文案
        insert = ("INSERT INTO infra_job_log (job_id, handler_name, execute_index, begin_time, status, create_time) "
                  "VALUES (0, 'e2eClean', 1, '{t}', 1, '{t}'); SELECT LAST_INSERT_ID();")
        old_ids = [int(run_sql(insert.format(t="2000-01-01 00:00:00"))[-1][0]) for _ in range(3)]
        recent = int(run_sql(insert.format(t="2999-01-01 00:00:00"))[-1][0])
        before = {log["id"] for log in job_logs(CLEAN_JOB_ID)}
        try:
            self.assertEqual(call("PUT", "/infra/job/trigger", id=CLEAN_JOB_ID), ok(True))
            logs = wait_logs(CLEAN_JOB_ID, lambda rows: any(r["id"] not in before and r["ended"] for r in rows))
            new = [log for log in logs if log["id"] not in before]
            self.assertEqual(len(new), 1, logs)
            self.assertEqual(new[0]["status"], 1)
            match = re.fullmatch(r"定时执行清理定时任务日志数量 (\d+) 个", new[0]["result"])
            self.assertIsNotNone(match, new[0]["result"])
            self.assertGreaterEqual(int(match.group(1)), 3)
            ids = ", ".join(map(str, old_ids + [recent]))
            self.assertEqual([int(r[0]) for r in run_sql(f"SELECT id FROM infra_job_log WHERE id IN ({ids});")],
                             [recent])
        finally:
            run_sql(f"DELETE FROM infra_job_log WHERE id = {recent};")

    def test_clean_jobs_cutoff_on_five_tables(self):
        # 五张表的清理（执行日志、访问日志、错误日志的 create_time，刷新令牌、访问令牌的 expires_time）：截止值是
        # Java LocalDateTime.now().minusDays(14) 的墙上值，以文本与列的墙上值比较；截止前 30 秒的行删除，截止后
        # 2 分钟的行保留。夏令时跳过的墙上时刻在 framework/db 的 TestCleanCutoffMatchesJava 对照 JDK 实跑
        wall = datetime.datetime.now(SERVER_ZONE).replace(tzinfo=None, microsecond=0) - datetime.timedelta(days=14)
        old = (wall - datetime.timedelta(seconds=30)).isoformat(" ")
        fresh = (wall + datetime.timedelta(minutes=2)).isoformat(" ")
        mark = "e2eCut" + tag()
        inserts = {
            "infra_job_log": "INSERT INTO infra_job_log (job_id, handler_name, execute_index, begin_time, status, "
                             "create_time) VALUES (0, '{m}', 1, '{t}', 1, '{t}')",
            "infra_api_access_log": "INSERT INTO infra_api_access_log (application_name, user_ip, user_agent, begin_time, "
                                    "end_time, duration, create_time) VALUES ('{m}', '', '', '{t}', '{t}', 0, '{t}')",
            "infra_api_error_log": "INSERT INTO infra_api_error_log (trace_id, application_name, request_method, "
                                   "request_url, request_params, user_ip, user_agent, exception_time, exception_message, "
                                   "exception_root_cause_message, exception_stack_trace, exception_class_name, "
                                   "exception_file_name, exception_method_name, exception_line_number, process_status, "
                                   "create_time) VALUES ('', '{m}', '', '', '', '', '', '{t}', '', '', '', '', '', '', 0, "
                                   "0, '{t}')",
            "system_oauth2_refresh_token": "INSERT INTO system_oauth2_refresh_token (user_id, refresh_token, user_type, "
                                           "client_id, expires_time) VALUES (0, '{m}', 2, '{m}', '{t}')",
            "system_oauth2_access_token": "INSERT INTO system_oauth2_access_token (user_id, user_type, user_info, "
                                          "access_token, refresh_token, client_id, expires_time) VALUES "
                                          "(0, 2, '{{}}', '{m}', '{m}', '{m}', '{t}')",
        }
        rows = {}
        for table, sql in inserts.items():
            rows[table] = [int(run_sql(sql.format(m=mark, t=t) + "; SELECT LAST_INSERT_ID();")[-1][0]) for t in (old, fresh)]
        jobs = [insert_job(handler, 2, "0 0 3 * * ?") for handler in ("accessLogCleanJob", "errorLogCleanJob",
                                                                         "tokenCleanJob")]
        try:
            for job_id in [CLEAN_JOB_ID] + jobs:
                before = {log["id"] for log in job_logs(job_id)}
                self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
                logs = wait_logs(job_id, lambda r: any(x["id"] not in before and x["ended"] for x in r))
                self.assertEqual([x["status"] for x in logs if x["id"] not in before], [1], logs)
            for table, (old_id, fresh_id) in rows.items():
                with self.subTest(table=table):
                    self.assertEqual([int(r[0]) for r in run_sql(
                        f"SELECT id FROM {table} WHERE id IN ({old_id}, {fresh_id}) ORDER BY id;")], [fresh_id])
        finally:
            for table, ids in rows.items():
                run_sql(f"DELETE FROM {table} WHERE id IN ({ids[0]}, {ids[1]});")
            for job_id in jobs:
                soft_delete(job_id)

    def test_trigger_does_not_retry(self):
        handler = "e2eMissing" + tag()
        job_id = insert_job(handler, 2, "0 0 3 * * ?", retry_count=3, retry_interval=10)
        try:
            self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
            logs = wait_logs(job_id, lambda rows: len(rows) >= 1 and rows[0]["ended"])
            time.sleep(1)
            logs = job_logs(job_id)
            self.assertEqual([(log["executeIndex"], log["status"], log["result"]) for log in logs],
                             [(1, 2, f"NoSuchBeanDefinitionException: No bean named '{handler}' available")])
        finally:
            soft_delete(job_id)

    def test_startup_skip_and_sync_schedules_unknown_handlers(self):
        seeds = ", ".join(sql_string(name) for name in SEED_UNKNOWN)
        seed_ids = [int(r[0]) for r in run_sql(
            f"SELECT id FROM infra_job WHERE handler_name IN ({seeds}) AND status = 1 AND deleted = 0 ORDER BY id;")]
        self.assertEqual(len(seed_ids), 4)
        id_list = ", ".join(map(str, seed_ids))
        # 启动时不调度处理器未登记的开启任务（ai2IndexJob 每 5 秒）：服务已运行一段时间，仍没有它们的日志
        self.assertEqual(count(f"SELECT COUNT(*) FROM infra_job_log WHERE job_id IN ({id_list});"), 0)

        handler = "e2eMissing" + tag()
        job_id = insert_job(handler, 1, "* * * * * ?", retry_count=2, retry_interval=100)
        try:
            time.sleep(1.5)
            self.assertEqual(job_logs(job_id), [], "直接写库的任务在同步前不调度")
            # 「同步」按库重建调度：处理器未登记的开启任务也调度，到点写失败日志并按次数重试
            self.assertEqual(call("POST", "/infra/job/sync"), ok(True))
            logs = wait_logs(job_id, lambda rows: len(rows) >= 3 and rows[2]["ended"])
            message = f"NoSuchBeanDefinitionException: No bean named '{handler}' available"
            self.assertEqual([(log["executeIndex"], log["status"], log["result"]) for log in logs[:3]],
                             [(1, 2, message), (2, 2, message), (3, 2, message)])
            self.assertTrue(all(log["ended"] and log["durationOk"] and log["handlerParam"] is None for log in logs[:3]))
            seed_logs = wait_logs(seed_ids[0], lambda rows: len(rows) >= 1, timeout=8)
            self.assertTrue(seed_logs, "同步后 ai2IndexJob 应按 0/5 秒调度")

            # 暂停后不再触发（等进行中的重试结束）
            self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
            time.sleep(1.5)
            settled = len(job_logs(job_id))
            time.sleep(2)
            self.assertEqual(len(job_logs(job_id)), settled)
        finally:
            soft_delete(job_id)
            # 恢复种子：先暂停并同步停止调度，再改回开启（不同步，调度保持停止，与启动后一致）
            run_sql(f"UPDATE infra_job SET status = 2 WHERE id IN ({id_list});")
            call("POST", "/infra/job/sync")
            run_sql(f"UPDATE infra_job SET status = 1 WHERE id IN ({id_list});")


class JobConcurrencyTest(unittest.TestCase):
    maxDiff = None

    def test_concurrent_create_and_rename_same_handler(self):
        # 8 个创建与 1 个把别的任务改成同一处理器名的修改同时到达：只有一个成功，其余报处理器已存在，
        # 库里只留一个使用该处理器名的有效任务（Java 的 JobKey 即处理器名，同名只能有一个调度）
        run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
        other = insert_job("e2eMissing" + tag(), 1, "0 0 3 * * ?")
        root_token()
        barrier = threading.Barrier(9)
        results = []

        def create(i):
            barrier.wait()
            results.append(("create", call("POST", "/infra/job/create", job_body(name=f"e2e 并发 {i}"))))

        def rename():
            barrier.wait()
            results.append(("update", call("PUT", "/infra/job/update", job_body(id=other, name="e2e 并发改名"))))

        threads = [threading.Thread(target=create, args=(i,)) for i in range(8)] + [threading.Thread(target=rename)]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            self.assertEqual(len(results), 9, results)
            winners = [(kind, body) for kind, body in results if body["code"] == 0]
            self.assertEqual(len(winners), 1, results)
            self.assertTrue(all(body == HANDLER_EXISTS for _, body in results if body["code"] != 0), results)
            rows = [int(r[0]) for r in run_sql(
                "SELECT id FROM infra_job WHERE handler_name = 'tokenCleanJob' AND deleted = 0;")]
            kind, body = winners[0]
            self.assertEqual(rows, [body["data"] if kind == "create" else other])
            # 唯一的有效任务「执行一次」：日志记在它的编号下
            winner = rows[0]
            self.assertEqual(call("PUT", "/infra/job/trigger", id=winner), ok(True))
            logs = wait_logs(winner, lambda r: len(r) == 1 and r[0]["ended"])
            self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1)])
        finally:
            run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
            soft_delete(other)

    def interrupted_write(self, job_id, method, path, query):
        """另一个会话锁住任务行，请求阻塞在写库时客户端断开，再放开行锁。"""
        lock = RowLock("infra_job", job_id)
        try:
            sock = send_request(method, path, query)
            try:
                wait_blocked_update("infra_job")
            finally:
                sock.close()
            time.sleep(0.5)  # 服务端感知断开、取消请求 ctx
        finally:
            lock.release()

    def assert_no_more_fires(self, job_id):
        time.sleep(1.5)  # 放开行锁前已开始的执行结束
        settled = len(job_logs(job_id))
        time.sleep(3)
        self.assertEqual(len(job_logs(job_id)), settled, "暂停或删除后不应再触发")

    def test_pause_and_delete_commit_when_client_disconnects(self):
        for action in ("pause", "delete"):
            with self.subTest(action=action):
                handler = "e2eMissing" + tag()
                job_id = insert_job(handler, 2, "* * * * * ?")
                try:
                    # 开启后按每秒触发（处理器未登记，写失败日志）
                    self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=1), ok(True))
                    self.assertGreaterEqual(len(wait_logs(job_id, lambda rows: len(rows) >= 2)), 2)
                    if action == "pause":
                        self.interrupted_write(job_id, "PUT", "/infra/job/update-status", {"id": job_id, "status": 2})
                        want = ["2", "0"]
                    else:
                        self.interrupted_write(job_id, "DELETE", "/infra/job/delete", {"id": job_id})
                        want = ["1", "1"]
                    deadline = time.monotonic() + 15
                    while run_sql(f"SELECT status, deleted + 0 FROM infra_job WHERE id = {job_id};")[-1] != want:
                        self.assertLess(time.monotonic(), deadline, "断开后写库应照常提交")
                        time.sleep(0.2)
                    self.assert_no_more_fires(job_id)
                finally:
                    soft_delete(job_id)

    def test_one_shot_fires_when_last_time_passes_during_write(self):
        # 创建与修改的写库被另一个会话的锁阻塞，表达式唯一的触发时刻在阻塞期间过去：放锁后写库提交，按写库前算好的
        # 第一次触发立即执行一次（Java 在事务里把它存进 Quartz 触发器，提交后按 Cron 触发器默认的 misfire 策略
        # FIRE_ONCE_NOW 触发一次），之后没有触发
        for action in ("create", "update"):
            with self.subTest(action=action):
                run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
                if action == "create":
                    # 不存在的编号：FOR UPDATE 取得间隙锁，挡住该编号的插入
                    job_id = count("SELECT IFNULL(MAX(id), 0) FROM infra_job;") + 1000
                else:
                    created = call("POST", "/infra/job/create", job_body())
                    self.assertEqual(created["code"], 0, created)
                    job_id = created["data"]
                if action == "create" and is_postgres():
                    # PostgreSQL 没有间隙锁，主键也取序列值：另一会话以 SHARE 模式锁表，挡住插入
                    lock = RowLock("infra_job", None, "LOCK TABLE infra_job IN SHARE MODE")
                else:
                    lock = RowLock("infra_job", job_id)
                released = False
                try:
                    cron, at = one_shot_cron(4)
                    results = []
                    if action == "create":
                        thread = threading.Thread(target=lambda: results.append(
                            call("POST", "/infra/job/create", job_body(id=job_id, cronExpression=cron))))
                        statement, want = "INSERT INTO", ok(job_id)
                    else:
                        thread = threading.Thread(target=lambda: results.append(
                            call("PUT", "/infra/job/update", job_body(id=job_id, cronExpression=cron))))
                        statement, want = "UPDATE", ok(True)
                    thread.start()
                    wait_blocked_update("infra_job", statement=statement)
                    sleep_until(at + datetime.timedelta(seconds=1.5))
                    self.assertEqual(job_logs(job_id), [], "写库提交前不应触发")
                    lock.release()
                    released = True
                    thread.join(timeout=30)
                    if action == "create" and is_postgres():
                        self.assertEqual(results[0]["code"], 0, results)
                        job_id = results[0]["data"]
                    else:
                        self.assertEqual(results, [want])
                    logs = wait_logs(job_id, lambda rows: len(rows) == 1 and rows[0]["ended"], timeout=10)
                    self.assertEqual([(log["executeIndex"], log["status"]) for log in logs], [(1, 1)])
                    time.sleep(2)
                    self.assertEqual(len(job_logs(job_id)), 1, "唯一的触发之后不应再执行")
                finally:
                    if not released:
                        lock.release()
                    soft_delete(job_id)

    def test_delete_cancels_queued_trigger(self):
        self.check_removal_cancels_queued_trigger("delete")

    def test_sync_cancels_queued_trigger_of_removed_job(self):
        # 直接写库删除只有排队中「执行一次」、不在调度中的任务，再「同步」：排队随之取消
        self.check_removal_cancels_queued_trigger("sync")

    def check_removal_cancels_queued_trigger(self, removal):
        # 处理器 H（未登记）的任务 holder 按每秒触发，失败后等 15 秒重试：等待期间占着 H（同一处理器同一时刻只执行一次），
        # 不占数据库连接，单连接池同样适用。期间同一处理器的任务 queued、kept 各「执行一次」排队；删除 queued，
        # 占用结束后 queued 不执行，kept 照常执行（写一条失败日志）
        handler = "e2eMissing" + tag()
        holder = insert_job(handler, 2, "* * * * * ?", retry_count=1, retry_interval=15_000)
        queued = insert_job(handler, 2, "0 0 3 * * ?")
        kept = insert_job(handler, 2, "0 0 3 * * ?")
        try:
            self.assertEqual(call("PUT", "/infra/job/update-status", id=holder, status=1), ok(True))
            wait_logs(holder, lambda rows: len(rows) >= 1 and rows[0]["ended"])
            # 暂停 holder：之后不再触发，已开始的重试等待照常进行
            self.assertEqual(call("PUT", "/infra/job/update-status", id=holder, status=2), ok(True))
            self.assertEqual(call("PUT", "/infra/job/trigger", id=queued), ok(True))
            self.assertEqual(call("PUT", "/infra/job/trigger", id=kept), ok(True))
            time.sleep(0.5)
            self.assertEqual((job_logs(queued), job_logs(kept)), ([], []), "处理器占用中，应排队未开始")
            self.assertEqual([log["executeIndex"] for log in job_logs(holder)], [1], "holder 应仍在重试等待")
            if removal == "delete":
                self.assertEqual(call("DELETE", "/infra/job/delete", id=queued), ok(True))
            else:
                soft_delete(queued)
                with paused_seeds():  # 「同步」会调度处理器未登记的开启种子任务，期间先暂停它们
                    self.assertEqual(call("POST", "/infra/job/sync"), ok(True))
            self.assertEqual(call("PUT", "/infra/job/trigger", id=queued), NOT_EXISTS)

            retried = wait_logs(holder, lambda rows: len(rows) >= 2 and rows[1]["ended"], timeout=40)
            self.assertEqual([(log["executeIndex"], log["status"]) for log in retried], [(1, 2), (2, 2)])
            kept_logs = wait_logs(kept, lambda rows: len(rows) == 1 and rows[0]["ended"])
            self.assertEqual([(log["executeIndex"], log["status"], log["result"]) for log in kept_logs],
                             [(1, 2, f"NoSuchBeanDefinitionException: No bean named '{handler}' available")])
            time.sleep(1.5)
            self.assertEqual(job_logs(queued), [], "删除后排队未开始的执行应保持取消")
        finally:
            for job_id in (holder, queued, kept):
                soft_delete(job_id)


if __name__ == "__main__":
    unittest.main()
