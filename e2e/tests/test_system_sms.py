"""System 短信的 HTTP E2E（主实例）。"""

import http.client
import json
import threading
import time
import unittest
import urllib.parse

from e2e_support import block_sms_insert, env, is_postgres, is_sqlserver, postgres_lock_wait, run_sql, wait_blocked_update
from test_auth_login import tenant_headers
from apilog_fixtures import wait_rows
from test_system_admin import HeldSession, ok

from system_sms import (
    CODE_TOO_FAST,
    new_mobile, new_ip, create_channel,
    create_template, log_row, anonymous, SmsChannelTemplateCases, SmsSendCases, SmsCallbackCases,
    SmsCodeCases,
)

# 其它测试模块也直接引用这些夹具。
__all__ = [
    "CODE_TOO_FAST", "SmsCallbackTest", "SmsChannelTemplateTest", "SmsCodeTest", "SmsSendTest",
    "create_channel", "create_template", "log_row", "new_ip", "new_mobile",
]


class SmsChannelTemplateTest(SmsChannelTemplateCases, unittest.TestCase):
    pass


class SmsSendTest(SmsSendCases, unittest.TestCase):
    pass


class SmsCallbackTest(SmsCallbackCases, unittest.TestCase):
    pass


class SmsCodeTest(SmsCodeCases, unittest.TestCase):
    def test_send_serialized_while_insert_is_slow(self):
        """签发写库很慢（另一个会话挡住 system_sms_code 的插入 20 秒）时，同一手机号的第二个签发仍报发送过快：
        修订前的 10 秒 Redis 租约在写库期间过期，第二个签发查不到第一条、等挡锁结束后两条都写入。"""
        if is_sqlserver():
            self.skipTest("SQL Server 未观察到 system_sms_code 的 INSERT 锁等待，无法复现 Java/MySQL 的 Redis 租约时序")
        _, _, mobile = self.user_with_mobile()
        if env("E2E_DB_KIND") in ("tidb", "oceanbase", "opengauss"):
            blocker = block_sms_insert(self, "system_sms_code", mobile, 20)
        elif env("E2E_DB_KIND") == "opengauss":
            # GaussDB Kernel 对 SHARE 关系锁的等待视图不稳定，使用同一 Java 事务边界下
            # 明确冲突所有访问的 ACCESS EXCLUSIVE，仍只断言真实未授予锁。
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN ACCESS EXCLUSIVE MODE; DO SLEEP(20); COMMIT;")
        elif is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP(20); COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(20); UNLOCK TABLES;")
        self.assertTrue(blocker.wait_locked())
        first = []
        sender = threading.Thread(target=lambda: first.append(
            anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip(), timeout=30)))
        sender.start()
        wait_blocked_update("system_sms_code", statement="INSERT INTO")
        # 第一个签发已等了 10.5 秒以上，挡锁窗口超过 Redis 租约且仍在请求超时预算内。
        time.sleep(10.5)
        second = anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip(), timeout=30)
        blocker.join()
        sender.join(30)
        self.assertFalse(sender.is_alive())
        self.assertEqual(first, [ok(True)])
        self.assertEqual(second, CODE_TOO_FAST)
        self.assertEqual(run_sql(f"SELECT COUNT(*), MAX(today_index) FROM system_sms_code WHERE mobile = '{mobile}';"),
                         [["1", "1"]])
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_sms_log WHERE mobile = '{mobile}';"), [["1"]])

    def disconnected_send(self, mobile, blocker, table, statement):
        """另一个会话（blocker）挡住 table 时发出签发请求，观察到它的 statement 在等锁后关闭连接，再等 1 秒。返回时 blocker 仍持锁、到它自己的 SLEEP 结束才放行：调用方用
        blocker.join() 等它；用例中途失败时由 addCleanup 等它结束，锁不会留给后面的用例。"""
        self.addCleanup(blocker.join)
        self.assertTrue(blocker.wait_locked())
        base = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        connection = http.client.HTTPConnection(base.hostname, base.port, timeout=30)
        try:
            connection.request("POST", "/admin-api/system/auth/send-sms-code",
                               body=json.dumps({"mobile": mobile, "scene": 21}),
                               headers={**tenant_headers(), "X-Forwarded-For": new_ip(),
                                        "Content-Type": "application/json"})
            if is_postgres() and table == "system_sms_template":
                # ORM 可能先查字段元数据，观察被挡住的元数据查询或模板读取。
                deadline = time.monotonic() + 30
                while run_sql("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
                              f"AND {postgres_lock_wait()} AND query LIKE '%{table}%';", rewrite=False)[-1][0] == "0":
                    if time.monotonic() > deadline:
                        raise AssertionError(f"没有观察到等待 {table} 表锁的会话")
                    time.sleep(0.05)
            else:
                wait_blocked_update(table, statement=statement)
        finally:
            connection.close()
        time.sleep(1)

    def counts(self, mobile):
        return (run_sql(f"SELECT COUNT(*) FROM system_sms_code WHERE mobile = '{mobile}';")[-1][0],
                run_sql(f"SELECT COUNT(*) FROM system_sms_log WHERE mobile = '{mobile}';")[-1][0])

    @staticmethod
    def error_log_count(mobile):
        return run_sql("SELECT COUNT(*) FROM infra_api_error_log "
                       "WHERE request_url = '/admin-api/system/auth/send-sms-code' "
                       f"AND request_params LIKE '%{mobile}%';")[-1][0]

    def assert_sent_once(self, mobile, blocker):
        """Java 9be291b8 在模板渠道关闭时断开连接，事务仍提交，只写一条 IGNORE 日志。"""
        blocker.join()
        rows = wait_rows("system_sms_log", ["template_code", "send_status"], f"mobile = '{mobile}'")
        self.assertEqual(rows, [{"template_code": "admin-sms-login", "send_status": "30"}])
        time.sleep(1)
        self.assertEqual(self.counts(mobile), ("1", "1"))
        self.assertEqual(self.error_log_count(mobile), "0", "断开连接不写 API 错误日志")

    def test_disconnect_before_commit_still_commits_and_sends(self):
        if is_sqlserver():
            self.skipTest("SQL Server 未观察到 system_sms_code 的 INSERT 锁等待，无法复现 Java/MySQL 的断开前提交时序")
        _, _, mobile = self.user_with_mobile()
        if env("E2E_DB_KIND") in ("tidb", "oceanbase", "opengauss"):
            blocker = block_sms_insert(self, "system_sms_code", mobile, 10)
        elif env("E2E_DB_KIND") == "opengauss":
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN ACCESS EXCLUSIVE MODE; DO SLEEP(10); COMMIT;")
        elif is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP(10); COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(10); UNLOCK TABLES;")
        self.disconnected_send(mobile, blocker, "system_sms_code", "INSERT INTO")
        self.assertEqual(self.counts(mobile), ("0", "0"), "断开时签发仍在等锁，尚未写入")
        self.assert_sent_once(mobile, blocker)

    def test_disconnect_after_commit_still_sends_once(self):
        if is_sqlserver():
            self.skipTest("SQL Server 未观察到 system_sms_log 的 INSERT 锁等待，无法复现 Java/MySQL 的断开后日志时序")
        _, _, mobile = self.user_with_mobile()
        if env("E2E_DB_KIND") in ("tidb", "oceanbase", "opengauss"):
            # 快照读不等行锁，改在验证码提交后的日志插入处断开。
            blocker = block_sms_insert(self, "system_sms_log", mobile, 10)
            self.disconnected_send(mobile, blocker, "system_sms_log", "INSERT INTO")
        elif env("E2E_DB_KIND") == "sqlserver":
            # SQL Server 的模板查询可能命中服务缓存，无法像 MySQL 一样稳定观察到表锁等待。
            # 改为挡住提交后的日志写入，仍验证验证码已提交、日志在断开后最终写入。
            blocker = HeldSession("LOCK TABLES system_sms_log WRITE; DO SLEEP(10); UNLOCK TABLES;")
            self.disconnected_send(mobile, blocker, "system_sms_log", "INSERT INTO")
        else:
            if is_postgres():
                blocker = HeldSession("BEGIN; LOCK TABLE system_sms_template IN ACCESS EXCLUSIVE MODE; DO SLEEP(10); COMMIT;")
            else:
                blocker = HeldSession("LOCK TABLES system_sms_template WRITE; DO SLEEP(10); UNLOCK TABLES;")
            # wait_blocked_update 用 LIKE 匹配。ORM 可显式列出字段，仍须等待同一张模板表。
            self.disconnected_send(mobile, blocker, "system_sms_template", "SELECT" if env("E2E_DB_KIND") == "sqlserver" else "SELECT % FROM")
        self.assertEqual(self.counts(mobile), ("1", "0"), "断开时验证码已提交、发送日志尚未写入")
        self.assert_sent_once(mobile, blocker)


if __name__ == "__main__":
    unittest.main()
