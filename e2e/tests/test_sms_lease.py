"""短信验证码签发在慢数据库下的串行保证。"""

import json
import threading
import time
import unittest
import urllib.request

from e2e_support import block_sms_insert, env, is_postgres, is_sqlserver, root_admin, run_sql, sql_string, wait_blocked_update
from test_auth_login import tenant_headers
from test_system_admin import GatedSession, granted_user, ok
from test_system_sms import CODE_TOO_FAST, new_ip, new_mobile

OLD_LEASE_SECONDS = 10
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def send_code(mobile, ip, timeout=60):
    """匿名发送登录验证码；超时比共用 request() 的 15 秒长，第一次签发要等后台会话提交。"""
    headers = {**tenant_headers(None), "Content-Type": "application/json", "X-Forwarded-For": ip}
    body = json.dumps({"mobile": mobile, "scene": 21}).encode("utf-8")
    req = urllib.request.Request(env("E2E_BASE_URL") + "/admin-api/system/auth/send-sms-code", data=body,
                                 headers=headers, method="POST")
    with _OPENER.open(req, timeout=timeout) as response:
        assert response.status == 200, response.status
        return json.loads(response.read().decode("utf-8"))


def current_row_lock_waits():
    """当前正在等待的 InnoDB 行锁数（Innodb_row_lock_current_waits）。"""
    if is_sqlserver():
        return int(run_sql(
            "SELECT COUNT(*) FROM sys.dm_exec_requests r "
            "CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
            "WHERE r.session_id <> @@SPID AND r.wait_type LIKE 'LCK%' "
            "AND LOWER(t.text) LIKE '%system_sms_code%';", rewrite=False)[0][0])
    return int(run_sql("SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_current_waits';")[0][1])


def wait_until(predicate, timeout, label):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(label)
        time.sleep(0.05)


def sqlserver_app_lock_held(marker):
    """SQL Server 的 sp_getapplock 不支持 IS_USED_LOCK，用 DMV 观察已授予的应用锁。"""
    if not is_sqlserver():
        return False
    # SQL Server 的 resource_description 只保留应用锁名的前 32 个字符。
    marker = marker[:32]
    return run_sql(
        "SELECT CASE WHEN EXISTS ("
        "SELECT 1 FROM sys.dm_tran_locks "
        "WHERE resource_type = 'APPLICATION' AND request_status = 'GRANT' "
        f"AND resource_description LIKE '%{marker}%') THEN 1 ELSE 0 END;",
        rewrite=False,
    )[0][0] == "1"


class SmsCodeSlowDatabaseTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.channels = run_sql("SELECT DISTINCT c.id, c.status FROM system_sms_channel c JOIN system_sms_template t "
                               "ON t.channel_id = c.id WHERE t.code IN ('admin-sms-login', 'admin-reset-password');")
        ids = ",".join(row[0] for row in cls.channels)
        run_sql(f"UPDATE system_sms_channel SET status = 1 WHERE id IN ({ids});")

    @classmethod
    def tearDownClass(cls):
        for channel_id, status in cls.channels:
            run_sql(f"UPDATE system_sms_channel SET status = {status} WHERE id = {channel_id};")

    def test_second_send_rejected_while_first_insert_waits_beyond_old_lease(self):
        _, _, username, _ = granted_user(root_admin()["tenant_id"], [])
        mobile = new_mobile()
        run_sql(f"UPDATE system_users SET mobile = '{mobile}' WHERE username = {sql_string(username)};")
        marker = f"e2e-api-sms-gap-{time.time_ns()}"
        hold_seconds = OLD_LEASE_SECONDS + 4
        if env("E2E_DB_KIND") in ("tidb", "oceanbase"):
            # TiDB 8.5 的 GET_LOCK(name, 0) 争用实测约等 1 秒，OceanBase 的锁等待采样也需要时间。
            # 延长后台事务，仍要求第二次签发在 3 秒内、第一次提交之前被拒绝。
            held = block_sms_insert(self, "system_sms_code", mobile, hold_seconds + 2)
            self.assertTrue(held.wait_locked(), "后台会话没有就绪")
            holder = held.thread
        elif is_postgres():
            # 显式放行，不让锁观测和容器启动耗时挤占第二次签发的 3 秒窗口。
            held = GatedSession("LOCK TABLE system_sms_code IN SHARE MODE")
            self.addCleanup(held.close)
            held.wait_at_gate()
            holder = held.thread
        elif is_sqlserver():
            # SQL Server 没有 InnoDB 间隙锁，用表级排它锁挡住验证码插入，
            # 仍通过应用锁标记持锁会话已就绪。
            holder = threading.Thread(target=run_sql, args=(
                "BEGIN; LOCK TABLES system_sms_code WRITE; "
                f"DO GET_LOCK({sql_string(marker)}, 0); DO SLEEP({hold_seconds}); "
                "UNLOCK TABLES; DO RELEASE_LOCK(" + sql_string(marker) + ");",))
            holder.start()
            wait_until(lambda: sqlserver_app_lock_held(marker)
                       or not holder.is_alive(), 30, "后台会话没有就绪")
        else:
            if current_row_lock_waits() != 0:
                self.skipTest("库里已有别的行锁等待，无法据此判断签发在等待")
            # 后台会话：锁定读该手机号（没有行时锁住间隙），拿到命名锁作为就绪标记后保持 hold_seconds 秒再提交
            holder = threading.Thread(target=run_sql, args=(
                "SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ; START TRANSACTION; "
                f"SELECT COUNT(*) FROM system_sms_code WHERE mobile = '{mobile}' FOR UPDATE; "
                f"DO GET_LOCK({sql_string(marker)}, 0); DO SLEEP({hold_seconds}); COMMIT; "
                f"DO RELEASE_LOCK({sql_string(marker)});",))
            holder.start()
            wait_until(lambda: run_sql(f"SELECT IS_USED_LOCK({sql_string(marker)}) IS NOT NULL;")[0][0] == "1"
                       or not holder.is_alive(), 30, "后台会话没有就绪")
        self.assertTrue(holder.is_alive(), "后台会话提前结束")

        first = {}

        def first_send():
            started = time.monotonic()
            try:
                first["body"] = send_code(mobile, new_ip())
            except Exception as error:  # noqa: BLE001 线程里的异常交给主线程断言
                first["error"] = repr(error)
            first["seconds"] = time.monotonic() - started

        sender = threading.Thread(target=first_send)
        sender.start()
        if is_postgres() or env("E2E_DB_KIND") in ("tidb", "oceanbase"):
            wait_blocked_update("system_sms_code", timeout=10, statement="INSERT INTO")
        else:
            wait_until(lambda: current_row_lock_waits() > 0 or not sender.is_alive(), 10, "第一次签发没有在 INSERT 处等待")
        self.assertTrue(sender.is_alive(), f"第一次签发没有等待后台会话：{first}")
        waiting_since = time.monotonic()

        # 等待超过原先的租期后发第二次签发
        time.sleep(OLD_LEASE_SECONDS + 0.8)
        self.assertTrue(sender.is_alive(), "第一次签发在后台会话提交前就结束了")
        started = time.monotonic()
        second = send_code(mobile, new_ip())
        second_seconds = time.monotonic() - started
        second_while_holding = holder.is_alive()
        if is_postgres():
            self.assertTrue(held.sleeping(), "第二次签发返回前闸门已放开")
            held.open()

        sender.join()
        holder.join()
        self.assertEqual(first.get("body"), ok(True), first)
        self.assertGreater(first["seconds"], OLD_LEASE_SECONDS, first)
        self.assertTrue(second_while_holding, "第二次签发返回时后台会话已提交，用例没有检验租期之后的并发")
        self.assertEqual(second, CODE_TOO_FAST)
        self.assertLess(second_seconds, 3, f"第二次签发应立即拒绝，实际 {second_seconds:.2f} 秒")
        self.assertGreater(time.monotonic() - waiting_since, OLD_LEASE_SECONDS)
        self.assertEqual(run_sql(f"SELECT COUNT(*), MAX(today_index) FROM system_sms_code WHERE mobile = '{mobile}';"),
                         [["1", "1"]])
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_sms_log WHERE mobile = '{mobile}';"), [["1"]])


if __name__ == "__main__":
    unittest.main()
