"""Infra 数据源配置的 HTTP E2E：/admin-api/infra/data-source-config/*。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：DataSourceConfigController（权限
infra:data-source-config:create/update/delete/query）、DataSourceConfigServiceImpl（创建只校验连接；修改先校验存在再校验
连接；批量删除直接 deleteByIds；编号 0 是主库，列表把主库放在最前）、DataSourceConfigSaveReqVO（四个字段 @NotNull）、
DataSourceConfigRespVO（id、name、url、username、createTime，不含密码）、EncryptTypeHandler（hutool AES，即
AES/ECB/PKCS5Padding，标准 Base64）。连接校验用本轮专用库（MySQL 或 PostgreSQL，按 run.sh --db）的真实账号，
另一种库只验证连不上时的失败。
"""

import subprocess
import unittest

import os
from e2e_support import create_tenant, env, is_postgres, is_sqlserver, request, run_sql
from test_auth_login import UNAUTHORIZED
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, tag

ENCRYPTOR_PASSWORD = "XDV71a+xqStEA3WH"  # Java mybatis-plus.encryptor.password 的默认值
NOT_EXISTS = error(1_001_007_000, "数据源配置不存在")
NOT_OK = error(1_001_007_001, "数据源配置不正确，无法进行连接")


def master_url():
    host = os.environ.get("E2E_DB_SERVER_HOST", "127.0.0.1")
    if is_sqlserver():
        # Go 使用 encrypt=disable，Node 的 mssql 连接串使用 trustServerCertificate=true。两者都对应
        # 本轮 SQL Server 自签名容器，按实现保留真实主库地址，不把一个实现的参数强塞给另一端。
        if os.environ.get("E2E_IMPL") in ("nodejs", "dotnet"):
            return f"jdbc:sqlserver://{host}:{env('E2E_DB_PORT')};databaseName={env('E2E_DB_NAME')};encrypt=true;trustServerCertificate=true"
        return f"jdbc:sqlserver://{host}:{env('E2E_DB_PORT')};databaseName={env('E2E_DB_NAME')};encrypt=disable"
    scheme = "postgresql" if is_postgres() else "mysql"
    return f"jdbc:{scheme}://{host}:{env('E2E_DB_PORT')}/{env('E2E_DB_NAME')}"


def jdbc_url(params=None):
    if is_sqlserver():
        return master_url()
    if params is None:
        params = "?encrypt=false" if is_sqlserver() else ("?sslmode=disable" if is_postgres() else \
            "?useSSL=false&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true"
        )
    return master_url() + params


def aes_decrypt(cipher_b64):
    """按 hutool AES（AES/ECB/PKCS5Padding，密钥为口令的 UTF-8 字节）解出密码，用本机 openssl。"""
    result = subprocess.run(
        ["openssl", "enc", "-d", "-aes-128-ecb", "-K", ENCRYPTOR_PASSWORD.encode("utf-8").hex(), "-base64", "-A"],
        input=cipher_b64.encode("ascii"), capture_output=True, check=True, timeout=30,
    )
    return result.stdout.decode("utf-8")


def save_body(name, url=None, password=None, **extra):
    body = {"name": name, "url": url or jdbc_url(), "username": env("E2E_DB_USER"),
            "password": env("E2E_DB_PASSWORD") if password is None else password}
    body.update(extra)
    return body


def stored_row(config_id):
    """库里的行：名称、地址、用户名、按 MySQL AES_DECRYPT（默认 aes-128-ecb）解出的密码、deleted、creator、updater；
    PostgreSQL 取出密文后用 openssl 解密。"""
    if is_postgres() or is_sqlserver():
        rows = run_sql("SELECT name, url, username, password, deleted, creator, updater FROM infra_data_source_config "
                       f"WHERE id = {int(config_id)};")
        return [*rows[0][:3], aes_decrypt(rows[0][3]), *rows[0][4:]] if rows else None
    rows = run_sql(
        "SELECT name, url, username, CAST(AES_DECRYPT(FROM_BASE64(password), '" + ENCRYPTOR_PASSWORD + "') AS CHAR), "
        f"deleted + 0, creator, updater FROM infra_data_source_config WHERE id = {int(config_id)};")
    return rows[0] if rows else None


class DataSourceConfigTest(unittest.TestCase):
    maxDiff = None

    def create(self, name):
        body = api("POST", "/infra/data-source-config/create", body=save_body(name))
        self.assertEqual(body["code"], 0, body)
        return body["data"]

    def test_master(self):
        master = {"id": 0, "name": "master", "url": master_url(),
                  "username": env("E2E_DB_USER"), "createTime": None}
        self.assertEqual(api("GET", "/infra/data-source-config/get", query={"id": 0}), ok(master))
        listed = api("GET", "/infra/data-source-config/list")
        self.assertEqual(listed["code"], 0, listed)
        self.assertEqual(listed["data"][0], master)
        self.assertEqual(api("GET", "/infra/data-source-config/get", query={"id": 987654321}), ok(None))

    def test_crud(self):
        name = "e2e-ds-" + tag()
        config_id = self.create(name)
        row = stored_row(config_id)
        self.assertEqual(row[:5], [name, jdbc_url(), env("E2E_DB_USER"), env("E2E_DB_PASSWORD"), "0"])
        self.assertNotIn(row[5], ("", "NULL"))
        self.assertEqual(row[6], row[5])
        got = api("GET", "/infra/data-source-config/get", query={"id": config_id})
        self.assertCountEqual(list(got["data"]), ["id", "name", "url", "username", "createTime"])
        self.assertEqual((got["data"]["id"], got["data"]["name"], got["data"]["url"]), (config_id, name, jdbc_url()))
        self.assertIsInstance(got["data"]["createTime"], int)
        listed = api("GET", "/infra/data-source-config/list")["data"]
        self.assertIn(config_id, [item["id"] for item in listed])
        ids = [item["id"] for item in listed[1:]]
        self.assertEqual(ids, sorted(ids))

        # 修改：先校验存在再校验连接
        renamed = name + "-v2"
        url2 = jdbc_url("?currentSchema=public" if is_postgres() else "?sslMode=DISABLED")
        self.assertEqual(api("PUT", "/infra/data-source-config/update",
                             body=save_body(renamed, url=url2, id=config_id)), ok(True))
        self.assertEqual(stored_row(config_id)[:4], [renamed, url2, env("E2E_DB_USER"), env("E2E_DB_PASSWORD")])
        self.assertEqual(api("PUT", "/infra/data-source-config/update",
                             body=save_body(renamed, password="wrong-" + tag(), id=config_id)), NOT_OK)
        self.assertEqual(api("PUT", "/infra/data-source-config/update",
                             body=save_body("x", url="jdbc:oracle:thin:@h:1521:x", id=987654321)), NOT_EXISTS)
        self.assertEqual(api("PUT", "/infra/data-source-config/update", body=save_body("x")), NOT_EXISTS)

        # 删除写 deleted、updater
        self.assertEqual(api("DELETE", "/infra/data-source-config/delete", query={"id": config_id}), ok(True))
        row = stored_row(config_id)
        self.assertEqual(row[4], "1")
        self.assertEqual(row[6], row[5])
        self.assertEqual(api("GET", "/infra/data-source-config/get", query={"id": config_id}), ok(None))
        self.assertEqual(api("DELETE", "/infra/data-source-config/delete", query={"id": config_id}), NOT_EXISTS)

    def test_delete_list(self):
        first, second = self.create("e2e-ds-a-" + tag()), self.create("e2e-ds-b-" + tag())
        self.assertEqual(api("DELETE", "/infra/data-source-config/delete-list",
                             query={"ids": f"{first},{second},987654321"}), ok(True))
        self.assertEqual((stored_row(first)[4], stored_row(second)[4]), ("1", "1"))
        # deleteByIds 对空集合直接返回
        self.assertEqual(api("DELETE", "/infra/data-source-config/delete-list", query={"ids": ""}), ok(True))

    def test_connection_failures(self):
        for url in ("jdbc:oracle:thin:@127.0.0.1:1521:xe", "jdbc:postgresql://127.0.0.1:1/yudao", "not a url"):
            self.assertEqual(api("POST", "/infra/data-source-config/create", body=save_body("x", url=url)), NOT_OK, url)
        self.assertEqual(api("POST", "/infra/data-source-config/create",
                             body=save_body("x", password="wrong-" + tag())), NOT_OK)
        self.assertEqual(api("POST", "/infra/data-source-config/create",
                             body=save_body("x", url=master_url().rsplit("/", 1)[0] + "/no_such_db_" + tag())),
                         NOT_OK)

    def test_validation_and_permission(self):
        for field, message in (("name", "数据源名称不能为空"), ("url", "数据源连接不能为空"),
                               ("username", "用户名不能为空"), ("password", "密码不能为空")):
            body = save_body("x")
            body[field] = None
            self.assertEqual(api("POST", "/infra/data-source-config/create", body=body), invalid(message), field)
        tenant = create_tenant("e2e-ds-" + tag())
        _, _, username, password = granted_user(tenant, ["infra:data-source-config:query"])
        token = login_token(tenant, username, password)
        self.assertEqual(api("POST", "/infra/data-source-config/create", body=save_body("x"), token=token,
                             tenant_id=tenant), FORBIDDEN)
        self.assertEqual(api("GET", "/infra/data-source-config/list", token=token, tenant_id=tenant)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/infra/data-source-config/list"), UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
