"""显式主键、序列及租户隔离的共用用例。"""

import random

from e2e_support import create_admin, create_tenant, is_postgres, is_sqlserver, root_admin, run_sql
from test_system_admin import SYSTEM_ERROR, api, login_token, tag

CASES = {
    "dept": ("system_dept", "/system/dept/create",
             lambda s: {"name": "编号部门" + s, "sort": 1, "status": 0}),
    "post": ("system_post", "/system/post/create",
             lambda s: {"name": "编号岗位" + s, "code": "explicit_" + s, "sort": 1, "status": 0}),
    "dict-type": ("system_dict_type", "/system/dict-type/create",
                  lambda s: {"name": "编号字典" + s, "type": "explicit_" + s, "status": 0}),
}
TENANT_TABLES = ("system_dept", "system_post", "system_role", "system_users")


def free_id(table):
    """取一段远离现有数据的编号，避免与同库其它用例的自增值相撞。"""
    current = int(run_sql(f"SELECT COALESCE(MAX(id), 0) FROM {table};")[-1][0])
    return current + 1_000_000 + random.randint(0, 900_000)


def stored(table, row_id):
    return run_sql(f"SELECT id, tenant_id FROM {table} WHERE id = {row_id};") if table in TENANT_TABLES \
        else run_sql(f"SELECT id FROM {table} WHERE id = {row_id};")


class ExplicitIdCases:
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

    def test_dict_data(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        dict_type = "explicit_" + tag()
        self.assertEqual(self.create("/system/dict-type/create",
                                     {"name": "编号字典" + tag(), "type": dict_type, "status": 0})["code"], 0)
        self.check_route("dict-data", "system_dict_data", "/system/dict-data/create",
                         lambda s: {"sort": 1, "label": "标签" + s, "value": "v" + s, "dictType": dict_type,
                                    "status": 0})

    def test_primary_key_is_global_across_tenants(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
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
