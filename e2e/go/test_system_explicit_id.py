"""部门、岗位、字典类型、字典数据的创建请求体里的显式 id：MySQL 照写，PostgreSQL 取序列值（主实例）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- DeptServiceImpl#createDept、PostServiceImpl#createPost、DictTypeServiceImpl#createDictType、DictDataServiceImpl#createDictData：
  `BeanUtils.toBean(createReqVO, XxxDO.class)` 把同名的 id 带进实体后 insert
- 四个 DO 都是 `@TableId private Long id`，`mybatis-plus.global-config.db-config.id-type: NONE` 经
  IdTypeEnvironmentPostProcessor 在 MySQL 上适配为 AUTO：id 非 null 时写入该列，null 时由数据库自增；
  MySQL 默认 sql_mode 下写入 0 同样自增
- 主键冲突抛 DuplicateKeyException，框架没有专门处理，GlobalExceptionHandler#defaultExceptionHandler 返回系统异常
- 负数 id：照写后 Connector/J 9.7.0 按 BIGINT UNSIGNED 回填生成键，MyBatis 3.5.19 取 Long 越界抛异常，返回系统异常，
  四个创建方法没有事务、行保留（MyBatis-Plus 3.5.18.1 + MySQL 8.4 实跑，go/AGENTS.md 第 13 节）
- PostgreSQL：id-type 适配为 INPUT，DO 上的 @KeySequence 经 MyBatis SelectKeyGenerator 在插入前无条件取
  `<表名>_seq` 的 nextval 覆盖主键，请求里的 id（正数、负数、重复）都不生效
"""

import random
import unittest

from e2e_support import create_admin, create_tenant, is_postgres, root_admin, run_sql
from test_system_admin import SYSTEM_ERROR, api, login_token, tag

CASES = {
    "dept": ("system_dept", "/system/dept/create",
             lambda s: {"name": "编号部门" + s, "sort": 1, "status": 0}),
    "post": ("system_post", "/system/post/create",
             lambda s: {"name": "编号岗位" + s, "code": "explicit_" + s, "sort": 1, "status": 0}),
    "dict-type": ("system_dict_type", "/system/dict-type/create",
                  lambda s: {"name": "编号字典" + s, "type": "explicit_" + s, "status": 0}),
}


def free_id(table):
    """取一段远离现有数据的编号，避免与同库其它用例的自增值相撞。"""
    current = int(run_sql(f"SELECT COALESCE(MAX(id), 0) FROM {table};")[-1][0])
    return current + 1_000_000 + random.randint(0, 900_000)


def stored(table, row_id):
    return run_sql(f"SELECT id, tenant_id FROM {table} WHERE id = {row_id};") if table in ("system_dept", "system_post") \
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
                         if table in ("system_dept", "system_post") else [[str(created["data"])]])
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

    def test_dept_post_dict_type(self):
        for name, (table, path, body) in CASES.items():
            self.check_route(name, table, path, body)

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

    def test_negative_id_is_written_then_system_error(self):
        # 负数照写后按系统异常（Java 回填生成键越界，行已提交）；同一负数再建为主键冲突。结束时物理删除这些行
        dict_type = "explicit_" + tag()
        self.assertEqual(self.create("/system/dict-type/create",
                                     {"name": "编号字典" + tag(), "type": dict_type, "status": 0})["code"], 0)
        cases = {**CASES, "dict-data": ("system_dict_data", "/system/dict-data/create",
                                        lambda s: {"sort": 1, "label": "标签" + s, "value": "v" + s,
                                                   "dictType": dict_type, "status": 0})}
        written = []
        try:
            for name, (table, path, body) in cases.items():
                with self.subTest(route=name):
                    negative = -random.randint(1_000, 9_000_000)
                    if is_postgres():
                        self.check_sequence(table, path, body, negative)
                        continue
                    written.append((table, negative))
                    self.assertEqual(self.create(path, {**body(tag()), "id": negative}), SYSTEM_ERROR)
                    rows = stored(table, negative)
                    self.assertEqual(rows, [[str(negative), str(self.tenant)]] if table in ("system_dept", "system_post")
                                     else [[str(negative)]])
                    self.assertEqual(self.create(path, {**body(tag()), "id": negative}), SYSTEM_ERROR)
                    self.assertEqual(stored(table, negative), rows)
        finally:
            for table, negative in written:
                run_sql(f"DELETE FROM {table} WHERE id = {negative};")


if __name__ == "__main__":
    unittest.main()
