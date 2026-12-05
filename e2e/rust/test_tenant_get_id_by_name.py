"""GET /admin-api/system/tenant/get-id-by-name 的 HTTP E2E。

由 run.sh 启动专用 MySQL 与服务后运行，只通过 HTTP 访问服务；测试数据用 mysql 客户端写入本轮专用库。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8976509ce2e5efd57f71c51f6abb2a510）：
- TenantController#getTenantIdByName：@RequestParam("name")、@PermitAll、@TenantIgnore，
  返回 success(tenant != null ? tenant.getId() : null)
- TenantMapper#selectByName：MyBatis-Plus 逻辑删除，只查 deleted = 0
- GlobalExceptionHandler#missingServletRequestParameterExceptionHandler：HTTP 200，code 400，"请求参数缺失:name"
- CommonResult#success：code 0，msg 为空字符串；空值照常输出 null
- NumberSerializer：Long 严格落在 ±9007199254740991 之间输出数字，边界值及以外输出字符串
"""

import json
import os
import subprocess
import unittest
import urllib.parse
import urllib.request

PATH = "/admin-api/system/tenant/get-id-by-name"


def _env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"缺少环境变量 {name}，请通过 e2e/rust/run.sh 运行")
    return value


def _sql_string(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def run_sql(sql):
    """在本轮专用库执行 SQL，返回以制表符分隔的结果行。"""
    env = {key: value for key, value in os.environ.items()
           if key not in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")}
    env["MYSQL_PWD"] = _env("E2E_MYSQL_PASSWORD")
    result = subprocess.run(
        ["docker", "--context", _env("E2E_DOCKER_CONTEXT"), "exec", "-i", "-e", "MYSQL_PWD",
         _env("E2E_MYSQL_CONTAINER"), "mysql", "--protocol=TCP", "-h127.0.0.1",
         "-u" + _env("E2E_MYSQL_USER"), "--default-character-set=utf8mb4", "-N", "-B",
         _env("E2E_MYSQL_DATABASE")],
        input=sql.encode("utf-8"), env=env, capture_output=True, check=False, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError("执行测试 SQL 失败：" + result.stderr.decode("utf-8", "replace"))
    return [line.split("\t") for line in result.stdout.decode("utf-8").splitlines()]


def insert_tenant(name, deleted=False, tenant_id=None):
    """写入一个测试租户，返回编号。"""
    rows = run_sql(
        "INSERT INTO system_tenant "
        "(id, name, contact_name, status, package_id, expire_time, account_count, deleted) VALUES ("
        + ("NULL" if tenant_id is None else str(int(tenant_id))) + ", " + _sql_string(name)
        + ", 'e2e', 0, 0, '2099-01-01 00:00:00', 1, " + ("b'1'" if deleted else "b'0'") + ");"
        "SELECT " + ("LAST_INSERT_ID()" if tenant_id is None else str(int(tenant_id))) + ";"
    )
    return int(rows[-1][0])


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(query, headers=None):
    """GET 接口，断言 HTTP 200 与 JSON 内容类型，返回解析后的响应体。"""
    url = _env("E2E_BASE_URL") + PATH + query
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    with _OPENER.open(request, timeout=10) as response:
        assert response.status == 200, response.status
        content_type = response.headers.get("Content-Type", "")
        assert content_type.startswith("application/json"), content_type
        return json.loads(response.read().decode("utf-8"))


def by_name(name):
    return get("?" + urllib.parse.urlencode({"name": name}))


class GetTenantIdByNameTest(unittest.TestCase):
    maxDiff = None

    def test_found(self):
        tenant_id = insert_tenant("e2e 租户 found")
        self.assertEqual(by_name("e2e 租户 found"), {"code": 0, "msg": "", "data": tenant_id})

    def test_not_found(self):
        self.assertEqual(by_name("e2e not exists"), {"code": 0, "msg": "", "data": None})

    def test_missing_name(self):
        self.assertEqual(get(""), {"code": 400, "msg": "请求参数缺失:name", "data": None})

    def test_empty_name(self):
        self.assertEqual(get("?name="), {"code": 0, "msg": "", "data": None})

    def test_soft_deleted_is_invisible(self):
        insert_tenant("e2e soft deleted", deleted=True)
        self.assertEqual(by_name("e2e soft deleted"), {"code": 0, "msg": "", "data": None})

    def test_tenant_header_not_required(self):
        tenant_id = insert_tenant("e2e tenant header")
        for headers in ({}, {"tenant-id": "999999"}, {"tenant-id": "not-a-number"}):
            with self.subTest(headers=headers):
                self.assertEqual(get("?" + urllib.parse.urlencode({"name": "e2e tenant header"}), headers),
                                 {"code": 0, "msg": "", "data": tenant_id})

    def test_long_id_boundary(self):
        # 用负编号：显式写入正的大编号会抬高 AUTO_INCREMENT，使同一轮其它用例的自增编号越过安全整数
        insert_tenant("e2e long inside", tenant_id=-9007199254740990)
        insert_tenant("e2e long boundary", tenant_id=-9007199254740991)
        self.assertEqual(by_name("e2e long inside"), {"code": 0, "msg": "", "data": -9007199254740990})
        self.assertEqual(by_name("e2e long boundary"), {"code": 0, "msg": "", "data": "-9007199254740991"})


if __name__ == "__main__":
    unittest.main()
