"""请求体里超过微秒的 LocalDateTime：按微秒四舍五入后落库（php/AGENTS.md 第 13 节）。

经正常的租户修改接口写 expireTime，再读库里的行与详情接口的毫秒时间戳。Java 的 LocalDateTime 留着纳秒，写库时 pgjdbc
42.7.14 按微秒四舍五入：固定 Java 9be291b8 在 PostgreSQL 上实测（独立验收 8182cc1 报告「正常时间字段」）`.654321` 存
`.654321`、`.123456789` 存 `.123457`、`.999999900` 进到下一秒，详情分别返回 4070917230654、4070917230123、4070917231000；
修订前 PHP 截断，后两项存 `.123456`、`30.999999`，最后一项返回 4070917230999。MySQL 的 datetime 列不带小数秒，服务端把
带小数的参数舍入到秒（Connector/J 同样传微秒），三项分别存 31、30、31 秒。
"""

import secrets
import unittest

from e2e_support import is_postgres, run_sql
from test_system_admin import api

# 2099-01-01T02:20:30Z 加不同的小数（毫秒时间戳 4070917230000）
CASES = [
    ("2099-01-01T02:20:30.654321Z", ":30.654321", ":31", 4070917230654, 4070917231000),
    ("2099-01-01T02:20:30.123456789Z", ":30.123457", ":30", 4070917230123, 4070917230000),
    ("2099-01-01T02:20:30.999999900Z", ":31", ":31", 4070917231000, 4070917231000),
]


class TenantExpireTimePrecisionTest(unittest.TestCase):
    def test_update_rounds_to_microseconds(self):
        suffix = secrets.token_hex(4)
        package = api("POST", "/system/tenant-package/create", {"name": "e2e-precision-" + suffix, "status": 0, "menuIds": []})
        self.assertEqual(package["code"], 0, package)
        body = {"name": "e2e-precision-" + suffix, "contactName": "e2e", "status": 0, "websites": [],
                "packageId": package["data"], "expireTime": 4070908800000, "accountCount": 5,
                "username": "e2eprec" + suffix, "password": "pass1234"}
        created = api("POST", "/system/tenant/create", body)
        self.assertEqual(created["code"], 0, created)
        tenant_id = int(created["data"])
        for text, pg_suffix, mysql_suffix, pg_millis, mysql_millis in CASES:
            with self.subTest(expireTime=text):
                update = {key: value for key, value in body.items() if key not in ("username", "password")}
                updated = api("PUT", "/system/tenant/update", {**update, "id": tenant_id, "expireTime": text})
                self.assertEqual(updated, {"code": 0, "msg": "", "data": True})
                stored = run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant_id};")[0][0]
                got = api("GET", "/system/tenant/get", query={"id": tenant_id})
                self.assertEqual(got["code"], 0, got)
                print("EXPIRE_PRECISION", text, stored, got["data"]["expireTime"], flush=True)
                self.assertTrue(stored.endswith(pg_suffix if is_postgres() else mysql_suffix), stored)
                self.assertEqual(got["data"]["expireTime"], pg_millis if is_postgres() else mysql_millis)


if __name__ == "__main__":
    unittest.main()
