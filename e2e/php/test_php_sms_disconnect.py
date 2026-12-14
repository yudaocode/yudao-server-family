"""客户端在签发事务提交前断开时 PHP 的实际行为（php/AGENTS.md 第 7 节「客户端断开」）。

共用用例 e2e/go/test_system_sms.SmsCodeTest.test_disconnect_before_commit_sends_nothing 断言 Go 的做法：请求的 ctx
随连接关闭取消，签发事务回滚，不留验证码、不发送。PHP-FPM 没有这条取消链路：经 nginx 转发时客户端断开不会中止 FPM
脚本，等锁的 INSERT 放行后签发照常提交，提交后照常写发送日志（第 7 节的第一条分支）。2026-12-15 在 6762eee 之后的
HEAD 干净归档与工作区各实跑一次，共用用例都得到验证码 1 条、发送日志 1 条。

这里用共用用例的同一套挡锁与断开步骤，断言 PHP 的结果：断开时签发还在等锁、什么都没写；放行后验证码一条、
发送日志一条（渠道关闭，IGNORE）。Java 在这种情形下的行为没有实测，不据此声称与 Java 一致。
"""

import time
import unittest

import test_system_sms
from test_infra_apilog import wait_rows
from test_system_admin import HeldSession


class SmsDisconnectBeforeCommitTest(unittest.TestCase):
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
        blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(10); UNLOCK TABLES;")
        self.disconnected_send(mobile, blocker, "system_sms_code", "INSERT INTO")
        self.assertEqual(self.counts(mobile), ("0", "0"), "断开时签发仍在等锁，尚未写入")
        blocker.join()
        rows = wait_rows("system_sms_log", ["template_code", "send_status"], f"mobile = '{mobile}'")
        self.assertEqual(rows, [{"template_code": "admin-sms-login", "send_status": "30"}])
        time.sleep(1)
        self.assertEqual(self.counts(mobile), ("1", "1"), "FPM 脚本没有因断开中止：验证码提交、只发送一次")


if __name__ == "__main__":
    unittest.main()
