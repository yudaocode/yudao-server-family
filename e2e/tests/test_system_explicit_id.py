"""部门、岗位、字典、角色、菜单、用户、租户及套餐的创建请求体里的显式 id：MySQL 照写，PostgreSQL 取序列值（主实例）。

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

from e2e_support import is_postgres, is_sqlserver, run_sql, sql_string
from test_system_admin import SYSTEM_ERROR, login_token, operate_logs, tag
from system_explicit_id import CASES as BASE_CASES, ExplicitIdCases, free_id, stored

CASES = {
    **BASE_CASES,
    "role": ("system_role", "/system/role/create",
             lambda s: {"name": "编号角色" + s, "code": "explicit_" + s, "sort": 1, "status": 0}),
    "menu": ("system_menu", "/system/menu/create",
             lambda s: {"name": "编号菜单" + s, "type": 1, "sort": 1, "parentId": 0, "status": 0, "path": "/eid-" + s}),
    "user": ("system_users", "/system/user/create",
             lambda s: {"username": "eid" + s, "nickname": "编号用户", "password": "pass1234"}),
    "tenant-package": ("system_tenant_package", "/system/tenant-package/create",
                       lambda s: {"name": "编号套餐" + s, "status": 0, "menuIds": []}),
}


class ExplicitIdTest(ExplicitIdCases, unittest.TestCase):
    def test_dept_post_dict_type(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        for name, (table, path, body) in BASE_CASES.items():
            self.check_route(name, table, path, body)

    def test_negative_id_is_written_then_system_error(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        # 负数照写后按系统异常（Java 回填生成键越界，行已提交）；同一负数再建为主键冲突。结束时物理删除这些行
        dict_type = "explicit_" + tag()
        self.assertEqual(self.create("/system/dict-type/create",
                                     {"name": "编号字典" + tag(), "type": dict_type, "status": 0})["code"], 0)
        cases = {**BASE_CASES, "dict-data": ("system_dict_data", "/system/dict-data/create",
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

    def test_role_menu_user_and_package(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        for name in ("role", "menu", "user", "tenant-package"):
            table, path, body = CASES[name]
            self.check_route(name, table, path, body)

    def test_role_and_user_logs_use_explicit_id(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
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
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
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


if __name__ == "__main__":
    unittest.main()
