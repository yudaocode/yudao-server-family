"""定时任务、执行记录与并发控制。"""

import contextlib
import datetime
import socket
import time
import urllib.parse
import zoneinfo

from e2e_support import env, root_admin, run_sql, server_env, sql_string
from test_auth_login import bearer
from test_system_admin import api, error, root_token

NOT_EXISTS = error(1_001_001_000, "定时任务不存在")
HANDLER_EXISTS = error(1_001_001_001, "定时任务的处理器已经存在")
STATUS_INVALID = error(1_001_001_002, "只允许修改为开启或者关闭状态")
STATUS_EQUALS = error(1_001_001_003, "定时任务已经处于该状态，无需修改")
ONLY_NORMAL = error(1_001_001_004, "只有开启状态的任务，才可以修改")
CRON_INVALID = error(1_001_001_005, "CRON 表达式不正确")
BEAN_NOT_EXISTS = error(1_001_001_006, "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写")

DEMO_JOB_ID = 33  # 种子：demoJob，暂停
CLEAN_JOB_ID = 27  # 种子：jobLogCleanJob，暂停
STARTUP_UNKNOWN = "e2eStartupMissingJob"  # job-fixture.sh 在服务启动前写入
SEED_UNKNOWN = (STARTUP_UNKNOWN, "cmsCensusDispatchJob")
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


def one_shot_cron(seconds_ahead):
    """只在 seconds_ahead 秒后的那一秒触发一次的表达式（服务按默认时区 Asia/Shanghai 换算 Cron），及该时刻。"""
    at = datetime.datetime.now(SERVER_ZONE).replace(microsecond=0) + datetime.timedelta(seconds=seconds_ahead)
    return f"{at.second} {at.minute} {at.hour} {at.day} {at.month} ? {at.year}", at


def sleep_until(at):
    time.sleep(max(0.0, (at - datetime.datetime.now(SERVER_ZONE)).total_seconds()))


def send_request(method, path, query):
    """以根管理员发出管理接口请求、不读响应，返回连接（调用方关闭即断开，不等待服务端写入结果）。"""
    base = urllib.parse.urlsplit(env("E2E_BASE_URL"))
    headers = {**bearer(root_token(), root_admin()["tenant_id"]), "Host": base.netloc, "Content-Length": "0"}
    target = base.path.rstrip("/") + "/admin-api" + path + "?" + urllib.parse.urlencode(query)
    sock = socket.create_connection((base.hostname, base.port), timeout=10)
    head = f"{method} {target} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    sock.sendall(head.encode("utf-8"))
    return sock
