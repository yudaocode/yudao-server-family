"""部门、岗位、字典类型、字典数据、角色、菜单、用户、租户套餐、租户的创建请求体里的显式 id：MySQL 照写，
PostgreSQL 取序列值（主实例）。部门至字典数据的断言沿用 e2e/go/test_system_explicit_id.py（同一 Java 基线）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- DeptServiceImpl#createDept、PostServiceImpl#createPost、DictTypeServiceImpl#createDictType、DictDataServiceImpl#createDictData、
  RoleServiceImpl#createRole、MenuServiceImpl#createMenu、AdminUserServiceImpl#createUser、
  TenantPackageServiceImpl#createTenantPackage、TenantServiceImpl#createTenant：
  `BeanUtils.toBean(createReqVO, XxxDO.class)` 把同名的 id 带进实体后 insert；角色、用户的操作日志 bizId、用户岗位关联、
  新租户下的管理员角色与账号都用写入后的编号。TenantServiceImpl#createRole 新建 RoleSaveReqVO、TenantConvert#convert02
  手工构造 UserSaveReqVO，都不带 id，租户管理员角色与账号照常自增
- 这些 DO 都是 `@TableId private Long id`，`mybatis-plus.global-config.db-config.id-type: NONE` 经
  IdTypeEnvironmentPostProcessor 在 MySQL 上适配为 AUTO：id 非 null 时写入该列，null 时由数据库自增；
  MySQL 默认 sql_mode 下写入 0 同样自增
- 主键冲突抛 DuplicateKeyException，框架没有专门处理，GlobalExceptionHandler#defaultExceptionHandler 返回系统异常
- 与 Go 参照相同的差异（python/AGENTS.md）：负数 id 未实证 Java 的回填结果，按自增处理；只在本目录断言
- PostgreSQL：id-type 适配为 INPUT，这些 DO 上的 @KeySequence 经 MyBatis SelectKeyGenerator 在插入前无条件取
  `<表名>_seq` 的 nextval 覆盖主键，请求里的 id（正数、负数、重复）都不生效
"""

import random
import unittest

from e2e_support import create_admin, create_tenant, is_postgres, root_admin, run_sql, sql_string
from test_system_admin import SYSTEM_ERROR, api, login_token, operate_logs, tag

CASES = {
    "dept": ("system_dept", "/system/dept/create",
             lambda s: {"name": "编号部门" + s, "sort": 1, "status": 0}),
    "post": ("system_post", "/system/post/create",
             lambda s: {"name": "编号岗位" + s, "code": "explicit_" + s, "sort": 1, "status": 0}),
    "dict-type": ("system_dict_type", "/system/dict-type/create",
                  lambda s: {"name": "编号字典" + s, "type": "explicit_" + s, "status": 0}),
    "role": ("system_role", "/system/role/create",
             lambda s: {"name": "编号角色" + s, "code": "explicit_" + s, "sort": 1, "status": 0}),
    "menu": ("system_menu", "/system/menu/create",
             lambda s: {"name": "编号菜单" + s, "type": 1, "sort": 1, "parentId": 0, "status": 0, "path": "/eid-" + s}),
    "user": ("system_users", "/system/user/create",
             lambda s: {"username": "eid" + s, "nickname": "编号用户", "password": "pass1234"}),
    "tenant-package": ("system_tenant_package", "/system/tenant-package/create",
                       lambda s: {"name": "编号套餐" + s, "status": 0, "menuIds": []}),
}
TENANT_TABLES = ("system_dept", "system_post", "system_role", "system_users")


def free_id(table):
    """取一段远离现有数据的编号，避免与同库其它用例的自增值相撞。"""
    current = int(run_sql(f"SELECT COALESCE(MAX(id), 0) FROM {table};")[-1][0])
    return current + 1_000_000 + random.randint(0, 900_000)


def stored(table, row_id):
    return run_sql(f"SELECT id, tenant_id FROM {table} WHERE id = {row_id};") if table in TENANT_TABLES \
        else run_sql(f"SELECT id FROM {table} WHERE id = {row_id};")


class ExplicitIdTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def create(self, path, payload, token=None, tenant_id=None):
        return api("POST", path, payload, token=token, tenant_id=tenant_id or self.tenant)

    def check_sequence(self, table, path, body, requested, token=None, tenant_id=None):
        """PostgreSQL：请求里的 id 被序列值覆盖，行落在序列值上、归属请求的租户。"""
        created = self.create(path, {**body(tag()), "id": requested}, token, tenant_id)
        self.assertEqual(created["code"], 0, created)
        self.assertNotEqual(created["data"], requested)
        self.assertEqual(stored(table, requested), [])
        rows = stored(table, created["data"])
        self.assertEqual(rows, [[str(created["data"]), str(tenant_id or self.tenant)]]
                         if table in TENANT_TABLES else [[str(created["data"])]])
        return created["data"]

    def check_route(self, name, table, path, body):
        with self.subTest(route=name):
            requested = free_id(table)
            if is_postgres():
                first = self.check_sequence(table, path, body, requested)
                # 同一编号再建照常成功，取下一个序列值
                self.assertNotEqual(self.check_sequence(table, path, body, requested), first)
                for value in ("omit", None, 0):
                    payload = body(tag())
                    if value != "omit":
                        payload["id"] = value
                    generated = self.create(path, payload)["data"]
                    self.assertIsInstance(generated, int)
                    self.assertEqual(len(stored(table, generated)), 1)
                return requested
            created = self.create(path, {**body(tag()), "id": requested})
            self.assertEqual(created, {"code": 0, "msg": "", "data": requested})
            self.assertEqual(len(stored(table, requested)), 1)

            # 同一编号、不同业务键：主键冲突按系统异常，原行不变
            self.assertEqual(self.create(path, {**body(tag()), "id": requested}), SYSTEM_ERROR)
            self.assertEqual(len(stored(table, requested)), 1)

            # 省略、null、0：由数据库自增
            for value in ("omit", None, 0):
                payload = body(tag())
                if value != "omit":
                    payload["id"] = value
                generated = self.create(path, payload)["data"]
                self.assertIsInstance(generated, int)
                self.assertNotIn(generated, (requested, 0))
                self.assertEqual(len(stored(table, generated)), 1)
            return requested

    def test_all_create_routes(self):
        for name, (table, path, body) in CASES.items():
            self.check_route(name, table, path, body)

    def test_role_and_user_logs_use_explicit_id(self):
        # PostgreSQL 取序列值：日志与关联都用写入后的编号
        table, path, body = CASES["role"]
        requested = free_id(table)
        role_id = self.create(path, {**body(tag()), "id": requested})["data"]
        self.assertEqual(role_id != requested, is_postgres())
        self.assertEqual([row[0] for row in operate_logs(self.tenant, "SYSTEM 角色", role_id)], ["创建角色"])

        post_id = self.create("/system/post/create", CASES["post"][2](tag()))["data"]
        table, path, body = CASES["user"]
        requested = free_id(table)
        created = self.create(path, {**body(tag()), "id": requested, "postIds": [post_id]})
        self.assertEqual(created["code"], 0, created)
        user_id = created["data"]
        self.assertEqual(user_id != requested, is_postgres())
        self.assertEqual([row[0] for row in operate_logs(self.tenant, "SYSTEM 用户", user_id)], ["创建用户"])
        self.assertEqual(run_sql(f"SELECT user_id, post_id FROM system_user_post WHERE user_id = {user_id};"),
                         [[str(user_id), str(post_id)]])

    def test_tenant(self):
        suffix = tag()
        package = self.create("/system/tenant-package/create", {"name": "编号套餐" + suffix, "status": 0, "menuIds": []})
        self.assertEqual(package["code"], 0, package)
        requested = free_id("system_tenant")
        username = "eidadm" + suffix

        def tenant_body(name, user):
            return {"name": name, "contactName": "联系人", "status": 0, "websites": [], "packageId": package["data"],
                    "expireTime": 4070908800000, "accountCount": 5, "username": user, "password": "pass1234",
                    "id": requested}

        created = self.create("/system/tenant/create", tenant_body("eid-tenant-" + suffix, username))
        self.assertEqual(created["code"], 0, created)
        tenant_id = created["data"]
        # PostgreSQL 取序列值，请求里的编号不生效
        self.assertEqual(tenant_id != requested, is_postgres())
        # 管理员角色与账号建在该编号的租户下（自增编号），联系人回写为该账号
        admin_id, contact_user = run_sql(
            "SELECT u.id, t.contact_user_id FROM system_users u JOIN system_tenant t ON t.id = u.tenant_id "
            f"WHERE u.username = {sql_string(username)} AND u.tenant_id = {tenant_id};")[0]
        self.assertEqual(admin_id, contact_user)
        self.assertNotEqual(int(admin_id), tenant_id)
        admin_role = run_sql(f"SELECT id FROM system_role WHERE tenant_id = {tenant_id} AND code = 'tenant_admin';")
        self.assertEqual(len(admin_role), 1)
        self.assertEqual([row[0] for row in operate_logs(tenant_id, "SYSTEM 角色", admin_role[0][0])], ["创建角色"])
        self.assertTrue(login_token(tenant_id, username, "pass1234"))

        other_user = "eidadm" + tag()
        again = self.create("/system/tenant/create", tenant_body("eid-tenant-" + tag(), other_user))
        if is_postgres():
            # 同一编号再建照常成功，取下一个序列值
            self.assertEqual(again["code"], 0, again)
            self.assertNotIn(again["data"], (requested, tenant_id))
            self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_tenant WHERE id = {requested};"), [["0"]])
            return
        # 同一编号再建：租户主键冲突按系统异常，整体回滚，不留下第二个管理员账号
        self.assertEqual(again, SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(other_user)};"),
                         [["0"]])

    def test_dict_data(self):
        dict_type = "explicit_" + tag()
        self.assertEqual(self.create("/system/dict-type/create",
                                     {"name": "编号字典" + tag(), "type": dict_type, "status": 0})["code"], 0)
        self.check_route("dict-data", "system_dict_data", "/system/dict-data/create",
                         lambda s: {"sort": 1, "label": "标签" + s, "value": "v" + s, "dictType": dict_type,
                                    "status": 0})

    def test_primary_key_is_global_across_tenants(self):
        # 部门、岗位带 tenant_id，但主键全局唯一：另一租户用同一编号同样主键冲突，原租户的行不受影响
        other = create_tenant("e2e-explicit-" + tag())
        username, password = "e2eid" + tag(), "pass1234"
        create_admin(other, username, password)
        token = login_token(other, username, password)
        for name in ("dept", "post"):
            table, path, body = CASES[name]
            with self.subTest(route=name):
                requested = free_id(table)
                if is_postgres():
                    self.check_sequence(table, path, body, requested)
                    self.check_sequence(table, path, body, requested, token, other)
                    continue
                self.assertEqual(self.create(path, {**body(tag()), "id": requested})["data"], requested)
                self.assertEqual(self.create(path, {**body(tag()), "id": requested}, token, other), SYSTEM_ERROR)
                self.assertEqual(stored(table, requested), [[str(requested), str(self.tenant)]])
                # 另一租户的新编号照写，行归属该租户
                fresh = free_id(table)
                self.assertEqual(self.create(path, {**body(tag()), "id": fresh}, token, other)["data"], fresh)
                self.assertEqual(stored(table, fresh), [[str(fresh), str(other)]])

    def test_negative_id_is_generated(self):
        # 与 Go 参照相同的差异：负数 id 未实证 Java 的结果，保守地自增，不写负数
        table, path, body = CASES["post"]
        generated = self.create(path, {**body(tag()), "id": -5})["data"]
        self.assertGreater(generated, 0)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM {table} WHERE id < 0;")[-1][0], "0")


if __name__ == "__main__":
    unittest.main()
