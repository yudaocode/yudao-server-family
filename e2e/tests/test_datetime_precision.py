"""请求体里超过微秒的 LocalDateTime。"""

import secrets
import unittest

from e2e_support import is_mariadb, is_postgres, run_sql
from test_system_admin import api

# 2099-01-01T02:20:30Z 加不同的小数（毫秒时间戳 4070917230000）
# Connector/J 先舍入到微秒，写 DATETIME(0) 时 MySQL 四舍五入，MariaDB 默认截断。
# 输入、PostgreSQL 秒尾、MySQL 秒尾、MariaDB 秒尾、PostgreSQL 毫秒值
CASES = [
    ("2099-01-01T02:20:30.654321Z", ":30.654321", ":31", ":30", 4070917230654),
    ("2099-01-01T02:20:30.123456789Z", ":30.123457", ":30", ":30", 4070917230123),
    ("2099-01-01T02:20:30.999999900Z", ":31", ":31", ":31", 4070917231000),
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
        for text, pg_suffix, mysql_suffix, maria_suffix, pg_millis in CASES:
            with self.subTest(expireTime=text):
                update = {key: value for key, value in body.items() if key not in ("username", "password")}
                updated = api("PUT", "/system/tenant/update", {**update, "id": tenant_id, "expireTime": text})
                self.assertEqual(updated, {"code": 0, "msg": "", "data": True})
                stored = run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant_id};")[0][0]
                got = api("GET", "/system/tenant/get", query={"id": tenant_id})
                self.assertEqual(got["code"], 0, got)
                print("EXPIRE_PRECISION", text, stored, got["data"]["expireTime"], flush=True)
                seconds = maria_suffix if is_mariadb() else mysql_suffix
                self.assertTrue(stored.endswith(pg_suffix if is_postgres() else seconds), stored)
                self.assertEqual(got["data"]["expireTime"], pg_millis if is_postgres() else 4070917200000 + int(seconds[1:]) * 1000)


if __name__ == "__main__":
    unittest.main()
