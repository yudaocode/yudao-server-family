"""客户端在签发事务提交前、提交后断开时 PHP 的实际行为（php/AGENTS.md 第 7 节「客户端断开」）。

共用用例 e2e/go/test_system_sms.SmsCodeTest.test_disconnect_before_commit_sends_nothing 断言 Go 的做法：请求的 ctx
随连接关闭取消，签发事务回滚，不留验证码、不发送。PHP-FPM 没有这条取消链路：经 nginx 转发时客户端断开不会中止 FPM
脚本，等锁的 INSERT 放行后签发照常提交，提交后照常走发送流程（第 7 节的第一条分支）。这个共用用例在 run_tests.py
里排除、不运行；提交 4dff38d 的独立验收里验证码 1 条、发送日志 1 条的计数来自实际运行的本文件
test_disconnect_before_commit_still_commits_and_sends。

共用用例 test_disconnect_after_commit_still_sends_once 另断言 Go 的请求按取消结束、API 错误日志写
「验证码已提交，请求已取消，短信在后台继续发送: context canceled」。PHP 的计数部分与 Go 相同，但请求不会被取消，
错误日志为 0 条；提交 e039b24 的独立验收（默认全量）里本文件两个用例各运行一次并通过。

这里用共用用例的同一套挡锁与断开步骤，断言 PHP 的结果：提交前断开时签发还在等锁、什么都没写，提交后断开时验证码
已在库里、发送日志尚未写入；放行后都是验证码一条、发送日志一条，且不写 API 错误日志。验证码模板所在的渠道是关闭的，
发送日志是 IGNORE（send_status 30），正式代码照常提交、写这一条日志，没有对外投递短信。固定 Java 9be291b8 在真实
Tomcat、同样关闭渠道时两种断开的最终计数相同（验证码 1、IGNORE 发送日志 1、API 错误日志 0）；启用渠道后的投递没有实测。

PostgreSQL 上用表级锁（SHARE / ACCESS EXCLUSIVE）代替 MySQL 的 LOCK TABLES，断言相同。
"""

import http.client
import json
import time
import unittest
import urllib.parse

import test_system_sms
from e2e_support import env, is_postgres, run_sql
from test_auth_login import tenant_headers
from test_infra_apilog import wait_rows
from test_system_admin import HeldSession


class SmsDisconnectTest(unittest.TestCase):
    maxDiff = None

    # 关闭验证码模板所在的渠道、建带手机号的用户、挡锁后断开、计数，都沿用共用用例的实现。按模块引用：共用的 TestCase
    # 类一旦绑定到本模块的全局名字（含下划线开头的别名），unittest 会连同它的用例再跑一遍
    setUpClass = classmethod(test_system_sms.SmsCodeTest.setUpClass.__func__)
    tearDownClass = classmethod(test_system_sms.SmsCodeTest.tearDownClass.__func__)
    user_with_mobile = test_system_sms.SmsCodeTest.user_with_mobile
    disconnected_send = test_system_sms.SmsCodeTest.disconnected_send
    counts = test_system_sms.SmsCodeTest.counts

    def test_disconnect_before_commit_still_commits_and_sends(self):
        _, _, mobile = self.user_with_mobile()
        if is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP(10); COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(10); UNLOCK TABLES;")
        self.disconnected_send(mobile, blocker, "system_sms_code", "INSERT INTO")
        self.assertEqual(self.counts(mobile), ("0", "0"), "断开时签发仍在等锁，尚未写入")
        blocker.join()
        rows = wait_rows("system_sms_log", ["template_code", "send_status"], f"mobile = '{mobile}'")
        self.assertEqual(rows, [{"template_code": "admin-sms-login", "send_status": "30"}])
        time.sleep(1)
        self.assertEqual(self.counts(mobile), ("1", "1"), "FPM 脚本没有因断开中止：验证码提交、只写一条 IGNORE 发送日志")
        self.assertEqual(self.error_log_count(mobile), "0", "请求没有被取消，不写 API 错误日志")

    def test_disconnect_after_commit_still_sends_once(self):
        _, _, mobile = self.user_with_mobile()
        if is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_template IN ACCESS EXCLUSIVE MODE; DO SLEEP(10); COMMIT;")
            self.postgres_disconnected_send(mobile, blocker, "system_sms_template")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_template WRITE; DO SLEEP(10); UNLOCK TABLES;")
            self.disconnected_send(mobile, blocker, "system_sms_template", "SELECT * FROM")
        self.assertEqual(self.counts(mobile), ("1", "0"), "断开时验证码已提交、发送日志尚未写入")
        blocker.join()
        rows = wait_rows("system_sms_log", ["template_code", "send_status"], f"mobile = '{mobile}'")
        self.assertEqual(rows, [{"template_code": "admin-sms-login", "send_status": "30"}])
        time.sleep(1)
        self.assertEqual(self.counts(mobile), ("1", "1"), "只写一条 IGNORE 发送日志")
        self.assertEqual(self.error_log_count(mobile), "0", "请求没有被取消，不写 API 错误日志")

    def postgres_disconnected_send(self, mobile, blocker, table):
        """共用 disconnected_send 的同一套步骤，只换等锁的观察：PostgreSQL 上 ThinkORM（fields_cache 关闭）在每个连接
        首次查一张表前先读字段元数据，其中 pg_get_serial_sequence 对该表取 AccessShareLock，所以先被 ACCESS EXCLUSIVE
        挡住的是这条元数据查询（WHERE c.relname = '表名'），不是之后的 SELECT * FROM——同样发生在提交后的发送准备里。
        这里认任何正在等锁（wait_event_type 为 Lock）且语句里出现该表名的会话。"""
        self.addCleanup(blocker.join)
        self.assertTrue(blocker.wait_locked())
        base = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        connection = http.client.HTTPConnection(base.hostname, base.port, timeout=30)
        try:
            connection.request("POST", "/admin-api/system/auth/send-sms-code",
                               body=json.dumps({"mobile": mobile, "scene": 21}),
                               headers={**tenant_headers(), "X-Forwarded-For": test_system_sms.new_ip(),
                                        "Content-Type": "application/json"})
            deadline = time.monotonic() + 30
            while run_sql("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
                          f"AND wait_event_type = 'Lock' AND query LIKE '%{table}%';", rewrite=False)[-1][0] == "0":
                if time.monotonic() > deadline:
                    raise AssertionError(f"没有观察到等待 {table} 表锁的会话")
                time.sleep(0.05)
        finally:
            connection.close()
        time.sleep(1)

    @staticmethod
    def error_log_count(mobile):
        return run_sql("SELECT COUNT(*) FROM infra_api_error_log "
                       "WHERE request_url = '/admin-api/system/auth/send-sms-code' "
                       f"AND request_params LIKE '%{mobile}%';")[-1][0]


if __name__ == "__main__":
    unittest.main()
