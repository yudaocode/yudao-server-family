"""PHP 短信验证码签发在慢数据库下的串行保证（php/AGENTS.md 第 9、13 节「同一手机号并发签发只有一个成功」）。

共用用例 e2e/go/test_system_sms.SmsCodeTest.test_concurrent_send_for_same_mobile 只覆盖请求同时到达、都很快结束的情形。
这里让第一次签发在写库时卡住超过 10 秒（原先 Redis 签发锁的租期），再发第二次签发：

- 后台会话在 REPEATABLE READ 里对该手机号做锁定读（`FOR UPDATE`），idx_mobile 上的间隙锁让签发的 INSERT 等待；
- 第一次签发拿到签发锁、读完最新记录并占用 IP 额度后在 INSERT 处等待，等待超过 10 秒后发第二次签发（另一个 IP）；
- 第二次签发应立即报「短信发送过于频繁」，不能因为锁过期而读到同一条旧记录、随后也插入；
- 后台会话提交后，第一次签发完成：最终只有一条验证码（today_index 为 1）、一条短信日志。

不访问云厂商：测试期间关闭验证码模板所在的渠道，发送只记 IGNORE 日志（同 e2e/go/test_system_sms.SmsCodeTest）。

断言来源：Java SmsCodeServiceImpl#createSmsCode 没有手机号互斥（并发时都通过），串行签发是家族的增强，记在
php/AGENTS.md 第 13 节「短信」；错误码 1_002_014_005 照 Java ErrorCodeConstants.SMS_CODE_SEND_TOO_FAST。
"""

import json
import threading
import time
import unittest
import urllib.request

from e2e_support import env, is_postgres, root_admin, run_sql, sql_string, wait_blocked_update
from test_auth_login import tenant_headers
from test_system_admin import HeldSession, granted_user, ok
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
    return int(run_sql("SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_current_waits';")[0][1])


def wait_until(predicate, timeout, label):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(label)
        time.sleep(0.05)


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
        marker = f"e2e-php-sms-gap-{time.time_ns()}"
        hold_seconds = OLD_LEASE_SECONDS + 4
        if is_postgres():
            # PostgreSQL 没有间隙锁：后台会话以 SHARE 模式锁表挡住 INSERT（同 e2e/go 的 test_send_serialized_while_insert_is_slow）
            held = HeldSession(f"BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP({hold_seconds}); COMMIT;")
            self.addCleanup(held.join)
            self.assertTrue(held.wait_locked(), "后台会话没有就绪")
            holder = held.thread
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
        if is_postgres():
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
