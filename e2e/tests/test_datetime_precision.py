"""请求体里超过微秒的 LocalDateTime。"""

import datetime
import re
import secrets
import unittest
from zoneinfo import ZoneInfo

from e2e_support import is_mariadb, is_postgres, is_sqlserver, run_sql
from test_system_admin import api

# 2099-01-01T02:20:30Z 加不同的小数（毫秒时间戳 4070917230000）
# Connector/J 先舍入到微秒，写 DATETIME(0) 时 MySQL 四舍五入，MariaDB 默认截断。
# 输入、PostgreSQL 秒尾、MySQL 秒尾、MariaDB 秒尾、PostgreSQL 毫秒值
CASES = [
    ("2099-01-01T02:20:30.654321Z", ":30.654321", ":31", ":30", 4070917230654),
    ("2099-01-01T02:20:30.123456789Z", ":30.123457", ":30", ":30", 4070917230123),
    ("2099-01-01T02:20:30.999999900Z", ":31", ":31", ":31", 4070917231000),
]


def parse_datetime(value):
    """按 Java 的微秒四舍五入解析可能携带超过 6 位小数的时间。"""
    value = value.replace("Z", "+00:00").replace(" ", "T")
    head, separator, tail = value.partition(".")
    if not separator:
        return datetime.datetime.fromisoformat(head)
    match = re.fullmatch(r"(\d+)([+-].*)?", tail)
    if not match:
        raise ValueError(f"非法时间小数：{value}")
    digits, timezone = match.group(1), match.group(2) or ""
    microseconds = int(digits[:6].ljust(6, "0"))
    if len(digits) > 6 and int(digits[6]) >= 5:
        microseconds += 1
    return datetime.datetime.fromisoformat(head + timezone) + datetime.timedelta(microseconds=microseconds)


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
                if is_sqlserver():
                    # SQL Server 的 datetime2 与 Java LocalDateTime 一样保存服务时区墙上时间，
                    # 不是 MySQL Connector/J 的 UTC 文本。直接解析后按微秒比较，忽略 SQL Server
                    # datetime2(7) 比 Python 多出的第七位 0。
                    expected = parse_datetime(text).astimezone(
                        ZoneInfo("Asia/Shanghai")
                    ).replace(tzinfo=None)
                    actual = parse_datetime(stored)
                    self.assertEqual(actual, expected, stored)
                else:
                    self.assertTrue(stored.endswith(pg_suffix if is_postgres() else seconds), stored)
                if is_postgres():
                    expected_millis = pg_millis
                elif is_sqlserver():
                    expected_millis = int(parse_datetime(text).timestamp() * 1000)
                else:
                    expected_millis = 4070917200000 + int(seconds[1:]) * 1000
                self.assertEqual(got["data"]["expireTime"], expected_millis)


if __name__ == "__main__":
    unittest.main()
