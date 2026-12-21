"""手写模块分页接口的 LocalDateTime[] 与 LocalDateTime 查询参数（r23）：逐行重放固定 Java 9be291b8 直接绑定真实分页 VO
的实跑（e2e/support/fixtures/hand_datetime_java_probe.tsv，HandProbe.java 在 JDK 17.0.17、Spring 6.2.19 的
standalone MockMvc 上输出），经 HTTP 比较业务码，400 的比较完整文案。

字段上 @Schema 与 @DateTimeFormat 的声明顺序因 VO 而异（如 TenantPageReqVO 的 createTime、JobLogPageReqVO 的 beginTime
为 @DateTimeFormat 在前），`name[i]` 与任务日志单个值的错误把注解按这个顺序写进目标类型；单个 `name` 按 `,` 拆分失败时
报整个原值、目标类型不带注解，多个同名值报逐元素回退里第一个不是 ISO 的值。92acd26 手写分页端点实测的五条（文件、配置、
API 访问与错误日志的 `v.,v.`，任务日志的 `v.`；v 为空格分隔、秒后只有小数点）在其中：修订前业务码同为 400、文案不同
（一律报 String[] 与只带 @DateTimeFormat 的单个元素）。
"""
import json
import unittest
from pathlib import Path

from e2e_support import request
from test_auth_login import bearer
from test_system_admin import root_token

PROBE = Path(__file__).resolve().parents[1] / "support/fixtures/hand_datetime_java_probe.tsv"

# 固定 Java 的分页 VO → 各端同一接口
PATHS = {
    "NotifyTemplatePageReqVO": "/system/notify-template/page",
    "NotifyMessagePageReqVO": "/system/notify-message/page",
    "NotifyMessageMyPageReqVO": "/system/notify-message/my-page",
    "UserPageReqVO": "/system/user/page",
    "DictTypePageReqVO": "/system/dict-type/page",
    "RolePageReqVO": "/system/role/page",
    "TenantPageReqVO": "/system/tenant/page",
    "TenantPackagePageReqVO": "/system/tenant-package/page",
    "SmsChannelPageReqVO": "/system/sms-channel/page",
    "SmsTemplatePageReqVO": "/system/sms-template/page",
    "SmsLogPageReqVO": "/system/sms-log/page",
    "OperateLogPageReqVO": "/system/operate-log/page",
    "LoginLogPageReqVO": "/system/login-log/page",
    "MailTemplatePageReqVO": "/system/mail-template/page",
    "MailLogPageReqVO": "/system/mail-log/page",
    "SocialUserPageReqVO": "/system/social-user/page",
    "ApiAccessLogPageReqVO": "/infra/api-access-log/page",
    "ApiErrorLogPageReqVO": "/infra/api-error-log/page",
    "JobLogPageReqVO": "/infra/job-log/page",
    "ConfigPageReqVO": "/infra/config/page",
    "FileConfigPageReqVO": "/infra/file-config/page",
    "CodegenTablePageReqVO": "/infra/codegen/table/page",
    "FilePageReqVO": "/infra/file/page",
}


class HandDateTimeQueryTest(unittest.TestCase):
    maxDiff = None

    def test_matches_java(self):
        rows = [line.split("\t") for line in PROBE.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 23 * 17 + 2 * 6)
        self.assertEqual({row[0] for row in rows}, set(PATHS))
        token = root_token()
        mismatches = []
        for vo, field, _kind, query, result in rows:
            java = json.loads(result.removeprefix("200 "))
            actual = request("GET", f"/admin-api{PATHS[vo]}?pageNo=1&pageSize=10&{query}", headers=bearer(token))
            same = actual["code"] == java["code"] and (java["code"] != 400 or actual["msg"] == java["msg"])
            # Java 9be291b8 双库完整分页实跑：空串和空白绑定成 [] 和 [null]，LambdaQueryWrapperX
            # 使用 ArrayUtils.get 取区间两端，缺少边界仍正常分页。
            if same and java["code"] == 0:
                with self.subTest(vo=vo, query=query):
                    self.assertIsInstance(actual["data"]["list"], list)
                    self.assertIs(type(actual["data"]["total"]), int)
            if not same:
                mismatches.append((vo, query, java["code"], java["msg"], actual["code"], actual["msg"]))
        self.assertEqual(mismatches, [])
        reported = [row for row in rows if row[3].endswith("10:00:00.,2025-02-03%2010:00:00.")
                    and row[0] in ("FilePageReqVO", "ConfigPageReqVO", "ApiAccessLogPageReqVO", "ApiErrorLogPageReqVO")]
        reported += [row for row in rows if row[0] == "JobLogPageReqVO" and row[3] == "beginTime=2025-02-03%2010:00:00."]
        self.assertEqual(len(reported), 5)
        for vo, _field, _kind, query, result in reported:
            print(f"[evidence] {vo} {query} => {json.loads(result.removeprefix('200 '))['msg']}")


if __name__ == "__main__":
    unittest.main()
