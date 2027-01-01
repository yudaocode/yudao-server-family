"""Infra 参数配置的 HTTP E2E（主实例）：增删改查、key 唯一、系统内置不可删、不可见配置不返回值、
参数校验先于权限，以及 infra_config 忽略租户（各租户看到同一份配置）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- ConfigController（get-value-by-key 只需登录；不存在返回 null，不可见抛 CONFIG_GET_VALUE_ERROR_IF_VISIBLE；
  ConfigMapper#selectByKey 是 selectOne，多条命中按系统异常）
- ConfigServiceImpl（创建固定 type=2；更新先校验存在再校验 key；id 为 null 时两项校验后 updateById 不更新；
  删除与批量删除拒绝 type=1）、ConfigMapper#selectPage（name、config_key 模糊，type 精确，id 倒序）
- ConfigSaveReqVO 的校验文案（category 的 @Size 文案沿用 Java 的「参数名称不能超过 50 个字符」）
- ConfigDO 标注 @TenantIgnore；infra ErrorCodeConstants 的业务码与文案
"""


import unittest

from e2e_support import create_tenant, is_postgres, is_sqlserver, request, root_admin, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, tenant_headers
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, tag

NOT_EXISTS = error(1_001_000_001, "参数配置不存在")
DUPLICATE = error(1_001_000_002, "参数配置 key 重复")
SYSTEM_TYPE = error(1_001_000_003, "不能删除类型为系统内置的参数配置")
INVISIBLE = error(1_001_000_004, "获取参数配置失败，原因：不允许获取不可见配置")


def body(config_key, **overrides):
    return {"category": "e2e", "name": "e2e 参数", "key": config_key, "value": "v1", "visible": True, **overrides}


def insert_config(key, config_type, visible=True, value="seed"):
    bit = "b'1'" if visible else "b'0'"
    return int(run_sql("INSERT INTO infra_config (category, type, name, config_key, value, visible) VALUES "
                       f"('e2e', {config_type}, 'e2e 内置', {sql_string(key)}, {sql_string(value)}, {bit}); "
                       "SELECT LAST_INSERT_ID();")[-1][0])


def deleted(config_id):
    return run_sql(f"SELECT deleted + 0 FROM infra_config WHERE id = {config_id};")[-1][0] == "1"


class ConfigCrudTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def call(self, method, path, payload=None, **query):
        return api(method, "/infra/config" + path, payload, tenant_id=self.tenant, query=query or None)

    def test_create_get_update_page(self):
        key = "e2e.config." + tag()
        created = self.call("POST", "/create", body(key, remark="备注"))
        self.assertEqual(created["code"], 0, created)
        config_id = created["data"]
        got = self.call("GET", "/get", id=config_id)["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {
            "id": config_id, "category": "e2e", "name": "e2e 参数", "key": key, "value": "v1", "type": 2,
            "visible": True, "remark": "备注"})
        self.assertIsInstance(got["createTime"], int)
        self.assertEqual(self.call("GET", "/get", id=999_999_999), ok(None))

        # remark 为 null 不写；类型不随请求变
        self.assertEqual(self.call("PUT", "/update", body(key, id=config_id, value="v2", visible=False, type=1)),
                         ok(True))
        got = self.call("GET", "/get", id=config_id)["data"]
        self.assertEqual((got["value"], got["visible"], got["remark"], got["type"]), ("v2", False, "备注", 2))

        page = self.call("GET", "/page", pageNo=1, pageSize=10, key=key[4:], type=2)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [config_id]))
        self.assertEqual(self.call("GET", "/page", pageNo=1, pageSize=10, key=key, type=1)["data"],
                         {"list": [], "total": 0})
        self.assertEqual(self.call("GET", "/page", pageNo=1, pageSize=0), invalid("每页条数最小值为 1"))

    def test_key_unique_and_missing(self):
        key, other = "e2e.config." + tag(), "e2e.config." + tag()
        first = self.call("POST", "/create", body(key))["data"]
        second = self.call("POST", "/create", body(other))["data"]
        self.assertEqual(self.call("POST", "/create", body(key)), DUPLICATE)
        self.assertEqual(self.call("PUT", "/update", body(key, id=second)), DUPLICATE)
        self.assertEqual(self.call("PUT", "/update", body(key, id=first, name="自己")), ok(True))
        self.assertEqual(self.call("PUT", "/update", body("e2e.none." + tag(), id=999_999_999)), NOT_EXISTS)
        # id 为 null：存在校验跳过，key 唯一校验照做，之后不更新任何行
        self.assertEqual(self.call("PUT", "/update", body(key)), DUPLICATE)
        self.assertEqual(self.call("PUT", "/update", body("e2e.none." + tag(), value="nobody")), ok(True))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_config WHERE value = 'nobody';")[-1][0], "0")
        self.assertEqual(self.call("DELETE", "/delete", id=999_999_999), NOT_EXISTS)

    def test_system_type_cannot_be_deleted(self):
        builtin = insert_config("e2e.builtin." + tag(), 1)
        custom = self.call("POST", "/create", body("e2e.custom." + tag()))["data"]
        self.assertEqual(self.call("DELETE", "/delete", id=builtin), SYSTEM_TYPE)
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{custom},{builtin}"), SYSTEM_TYPE)
        self.assertFalse(deleted(custom))
        self.assertFalse(deleted(builtin))
        # 空集合：先 selectByIds 生成 IN () 报系统异常；null 成员匹配不到行
        self.assertEqual(self.call("DELETE", "/delete-list", ids=""), {"code": 500, "msg": "系统异常", "data": None})
        self.assertEqual(self.call("DELETE", "/delete-list", ids=","), ok(True))
        # 不存在的编号忽略
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{custom},999999999"), ok(True))
        self.assertTrue(deleted(custom))
        self.assertEqual(self.call("GET", "/get", id=custom), ok(None))
        other = self.call("POST", "/create", body("e2e.custom." + tag()))["data"]
        self.assertEqual(self.call("DELETE", "/delete", id=other), ok(True))
        self.assertTrue(deleted(other))

    def test_value_by_key(self):
        visible_key, hidden_key = "e2e.visible." + tag(), "e2e.hidden." + tag()
        insert_config(visible_key, 2, value="hello")
        insert_config(hidden_key, 2, visible=False)
        self.assertEqual(self.call("GET", "/get-value-by-key", key=visible_key), ok("hello"))
        self.assertEqual(self.call("GET", "/get-value-by-key", key=hidden_key), INVISIBLE)
        self.assertEqual(self.call("GET", "/get-value-by-key", key="e2e.none." + tag()), ok(None))
        self.assertEqual(self.call("GET", "/get-value-by-key"), error(400, "请求参数缺失:key"))

    def test_create_with_explicit_id(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        # ConfigConvert 同名映射 id，MyBatis-Plus 自增主键非 null 时写入该列：照用请求里的编号，主键冲突按系统异常
        explicit = int(run_sql("SELECT COALESCE(MAX(id), 0) FROM infra_config;")[-1][0]) + 1000 + int(tag(), 16) % 1000
        key = "e2e.explicit." + tag()
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功
            first = self.call("POST", "/create", body(key, id=explicit))["data"]
            self.assertNotEqual(first, explicit)
            self.assertEqual(self.call("GET", "/get", id=first)["data"]["key"], key)
            second = self.call("POST", "/create", body("e2e.explicit." + tag(), id=explicit))["data"]
            self.assertGreater(second, first)
            return
        self.assertEqual(self.call("POST", "/create", body(key, id=explicit)), ok(explicit))
        self.assertEqual(self.call("GET", "/get", id=explicit)["data"]["key"], key)
        self.assertEqual(self.call("POST", "/create", body("e2e.explicit." + tag(), id=explicit)),
                         {"code": 500, "msg": "系统异常", "data": None})
        # id 为 0 与不带一样自增
        zero = self.call("POST", "/create", body("e2e.explicit." + tag(), id=0))["data"]
        self.assertGreater(zero, explicit)

    def test_field_validation(self):
        key = "e2e.config." + tag()
        cases = (
            (body(key, category=""), "参数分组不能为空"),
            (body(key, category="x" * 51), "参数名称不能超过 50 个字符"),
            (body(key, name=" "), "参数名称不能为空"),
            (body(key, key="k" * 101), "参数键名长度不能超过 100 个字符"),
            (body(key, value="v" * 501), "参数键值长度不能超过 500 个字符"),
            (body(key, visible=None), "是否可见不能为空"),
        )
        for payload, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(self.call("POST", "/create", payload), invalid(msg))
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_config WHERE config_key = {sql_string(key)};")[-1][0],
                         "0")

    def test_duplicate_key_rows(self):
        # 直接写库留下两条同 key：读取与管理侧查重都走 ConfigMapper#selectByKey（selectOne），多行按系统异常
        key = "e2e.dup." + tag()
        first = insert_config(key, 2, value="one")
        insert_config(key, 2, value="two")
        system_error = {"code": 500, "msg": "系统异常", "data": None}
        with self.subTest(step="get"):
            self.assertEqual(self.call("GET", "/get-value-by-key", key=key), system_error)
        with self.subTest(step="create"):
            self.assertEqual(self.call("POST", "/create", body(key)), system_error)
        with self.subTest(step="update"):
            self.assertEqual(self.call("PUT", "/update", body(key, id=first, value="v3")), system_error)
        with self.subTest(step="unchanged"):
            self.assertEqual(self.call("GET", "/get", id=first)["data"]["value"], "one")
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_config WHERE config_key = {sql_string(key)};")[-1][0],
                         "2")


class ConfigPermissionAndTenantTest(unittest.TestCase):
    maxDiff = None

    def test_validation_before_permission_and_shared_rows(self):
        tenant_id = create_tenant("e2e-config-" + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:config:query"])
        token = login_token(tenant_id, username, password)
        key = "e2e.config." + tag()
        # 没有 infra:config:create：参数校验失败先返回 400，参数合法才轮到 403
        self.assertEqual(api("POST", "/infra/config/create", body(key, value=""), token, tenant_id),
                         invalid("参数键值不能为空"))
        self.assertEqual(api("POST", "/infra/config/create", body(key), token, tenant_id), FORBIDDEN)
        self.assertEqual(api("DELETE", "/infra/config/delete", token=token, tenant_id=tenant_id),
                         error(400, "请求参数缺失:id"))

        # infra_config 忽略租户：根租户创建的配置，其它租户有查询权限即可看到
        root_tenant = root_admin()["tenant_id"]
        config_id = api("POST", "/infra/config/create", body(key, value="shared"), tenant_id=root_tenant)["data"]
        self.assertEqual(api("GET", "/infra/config/get", token=token, tenant_id=tenant_id,
                             query={"id": config_id})["data"]["value"], "shared")
        self.assertEqual(api("GET", "/infra/config/get-value-by-key", token=token, tenant_id=tenant_id,
                             query={"key": key}), ok("shared"))
        self.assertEqual(run_sql(f"SELECT creator FROM infra_config WHERE id = {config_id};")[-1][0],
                         str(root_admin()["user_id"]))

    def test_value_by_key_requires_login(self):
        self.assertEqual(request("GET", "/admin-api/infra/config/get-value-by-key?key=x", headers=tenant_headers()),
                         UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
