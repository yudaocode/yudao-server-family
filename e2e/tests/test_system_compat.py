"""System/Infra 管理端与 Java 同源行为的兼容修订（首批至第四阶段独立评审的收口）。每类问题一组用例，可单独复测：

- HistoricalNullSetTest：Java 写入的历史 `Set<Long>` JSON 列含 null（角色数据范围部门、租户套餐菜单）仍可读取与使用；
- ExplicitIdTest：创建部门、岗位、字典类型、字典数据、角色、菜单、用户、套餐、租户时请求里的 id 照写（BeanUtils.toBean 后 insert）；
- DeleteAuditTest：主键逻辑删除（deleteById、deleteByIds）由删除者填充 updater，update_time 取服务端时区的当前时间
  （删除前回拨 update_time，并要求库时区与服务端时区不同，以区分列上的 ON UPDATE CURRENT_TIMESTAMP）；
  字典类型走自己的原生 UPDATE，不填充；
- OAuth2DeleteAuditTest：登出、禁用用户、刷新令牌过期时令牌行按 Java 的删除方式填充或不填充审计列；
- PageTimeRangeTest：分页的 LocalDateTime[] 先转换全部项（第三项不合法为参数错误），Mapper 只用前两项；覆盖全部带时间区间的分页；
- AssignUserRoleNullTest：分配用户角色时 roleIds 整体为 null 按空集合撤回全部角色，含 null 成员整体拒绝；
- DuplicateNameTest：租户名、套餐名查重用 selectOne，已有多条同名记录时按系统异常；
- ExpireTimeBoundaryTest：过期时间只含 hutool 空白字符时按缺值校验，ISO 偏移以 ±18:00 为界；
- PackageDeleteConsistencyTest：删除套餐先锁套餐行再计数引用，与正在创建租户、换套餐的事务串行。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：RoleDO、TenantPackageDO 的 JacksonTypeHandler；
PermissionServiceImpl#getDeptDataPermission、assignUserRole（CollUtil.subtract）；BaseMapperX 与 MyBatis-Plus 3.5.18.1
的 deleteById / deleteByIds / selectOne；DictTypeMapper#updateToDelete；TimestampLocalDateTimeDeserializer（StrUtil.isBlank、
DateTimeFormatter.ISO_DATE_TIME）；TenantServiceImpl、TenantPackageServiceImpl。
"""

import secrets
import unittest

from e2e_support import create_admin, create_menu, create_role, create_user, \
    is_postgres, is_sqlserver, request, root_admin, run_sql, sql_string
from test_auth_login import PERMISSION_INFO, bearer, login
from test_system_admin import PackageLockMixin, SYSTEM_ERROR, api, count, create_dept, error, granted_user, invalid, login_token, \
    new_package, ok, role_menus, set_dept, tag, tenant_on_package

PACKAGE_USED = error(1002016001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除")


def insert_package(name, menu_ids_text, status=0):
    """直接写库建一个套餐（menu_ids 原样写入，可写 Java 留下的 `[null]`），返回编号字符串。"""
    return run_sql("INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES "
                   f"({sql_string(name)}, {status}, '', {sql_string(menu_ids_text)}); SELECT LAST_INSERT_ID();")[-1][0]


def roomy_root_tenant():
    """根管理员所在租户放宽账号额度（各文件的用例都在这里建用户），返回租户编号。"""
    tenant_id = root_admin()["tenant_id"]
    run_sql(f"UPDATE system_tenant SET account_count = 100000 WHERE id = {tenant_id};")
    return tenant_id


# 应用时钟写入的 update_time 与库时钟比较的容差：下界放宽到 -60 秒，容忍 Docker 虚拟机与宿主机的时钟漂移；
# 库时区与服务端时区相差整数个小时，仍远在区间之外
CLOCK_LAG_RANGE = range(-60, 300)


def app_lag(column):
    """column 距应用时钟（Asia/Shanghai，+08:00）此刻的秒数的 SQL 表达式。PostgreSQL 的 NOW() 会被 run_sql 改写成
    LOCALTIMESTAMP，这里用 CURRENT_TIMESTAMP（timestamptz）换成 UTC 墙上时间再加 8 小时。"""
    if is_postgres():
        return f"CAST(EXTRACT(EPOCH FROM ((CURRENT_TIMESTAMP AT TIME ZONE 'UTC') + INTERVAL '8 hours' - {column})) AS INTEGER)"
    return f"TIMESTAMPDIFF(SECOND, {column}, CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', '+08:00'))"


def db_lag(column):
    """column 距库会话时钟此刻的秒数的 SQL 表达式。"""
    if is_postgres():
        return f"CAST(EXTRACT(EPOCH FROM (LOCALTIMESTAMP - {column})) AS INTEGER)"
    return f"TIMESTAMPDIFF(SECOND, {column}, NOW())"


def assert_db_zone_differs(test):
    """删除审计断言的前提：库会话时区不是服务端时区（+08:00），否则「应用显式写入」与「列的 ON UPDATE」无法区分。"""
    if is_postgres():
        sql = "SELECT CAST(EXTRACT(EPOCH FROM (LOCALTIMESTAMP - (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'))) AS INTEGER);"
    else:
        sql = "SELECT TIMESTAMPDIFF(SECOND, UTC_TIMESTAMP(), NOW());"
    offset = int(run_sql(sql)[0][0])
    if abs(offset - 8 * 3600) <= 600:
        test.skipTest("数据库会话时区与服务端同为 Asia/Shanghai，无法区分应用显式审计时间与列的 ON UPDATE 时间")
    test.assertGreater(abs(offset - 8 * 3600), 600, offset)


class HistoricalNullSetTest(unittest.TestCase):
    """Java 的 `Set<Long>` 字段允许 null 成员，JacksonTypeHandler 会写出 `[null]`、`[139,null]`；读取时 Java 正常返回，
    套餐菜单的 contains 匹配不到 null。Java DeptDataPermissionRule 转换 null 时拆箱失败，按系统异常处理。"""
    maxDiff = None

    def test_role_data_scope_dept_ids_with_null(self):
        tenant_id, suffix = roomy_root_tenant(), tag()
        dept = int(create_dept(tenant_id, "e2e 历史范围 " + suffix))
        own = int(create_dept(tenant_id, "e2e 历史本部 " + suffix))
        for stored in ("[null]", f"[{dept},null]"):
            with self.subTest(stored=stored):
                user_id, role_id, username, password = granted_user(
                    tenant_id, ["system:dept:query", "system:role:query"], data_scope=2)
                set_dept(user_id, own)
                run_sql(f"UPDATE system_role SET data_scope_dept_ids = {sql_string(stored)} WHERE id = {role_id};")
                token = login_token(tenant_id, username, password)

                # 权限信息、个人中心（角色展示）
                info = request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id))
                self.assertEqual(info["code"], 0, info)
                profile = api("GET", "/system/user/profile/get", token=token, tenant_id=tenant_id)
                self.assertEqual(profile["code"], 0, profile)
                self.assertIn(int(role_id), [role["id"] for role in profile["data"]["roles"]])

                # DeptDataPermissionRule 将 null 拆箱为 long 时失败。
                depts = api("GET", "/system/dept/list", token=token, tenant_id=tenant_id, query={"name": suffix})
                self.assertEqual(depts, SYSTEM_ERROR)

                # 角色展示原样返回 null 成员（HashSet：null 在 0 号桶）
                got = api("GET", "/system/role/get", token=token, tenant_id=tenant_id, query={"id": role_id})
                self.assertEqual(got["code"], 0, got)
                shown = got["data"]["dataScopeDeptIds"]
                # Long.hashCode 折叠高低位，HashMap 再扰动。与 null 同桶时保持插入顺序。
                key_hash = (dept ^ (dept >> 32)) & 0xffffffff
                bucket = (key_hash ^ (key_hash >> 16)) & 15
                expected = [None, dept] if bucket else [dept, None]
                self.assertEqual(shown, [None] if stored == "[null]" else expected)
                page = api("GET", "/system/role/page", tenant_id=tenant_id,
                           query={"pageNo": 1, "pageSize": 10, "code": "e2e_role_"})
                self.assertEqual(page["code"], 0, page)
                self.assertEqual(api("GET", "/system/role/simple-list", tenant_id=tenant_id)["code"], 0)

                # 停用、删除用户时的管理员角色检查读取这些角色
                self.assertEqual(api("PUT", "/system/user/update-status", {"id": int(user_id), "status": 1},
                                     tenant_id=tenant_id), ok(True))
                self.assertEqual(api("DELETE", "/system/user/delete", tenant_id=tenant_id, query={"id": user_id}),
                                 ok(True))

    def test_package_menu_ids_with_null(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu = int(create_menu("e2e 历史套餐 " + suffix, f"e2e:{suffix}:hist", menu_type=3))
        only_null = int(insert_package("e2e 历史空 " + suffix, "[null]"))
        mixed = int(insert_package("e2e 历史混 " + suffix, f"[{menu},null]"))

        # 详情、分页、精简列表都能读取；展示原样保留 null 成员
        got = api("GET", "/system/tenant-package/get", query={"id": only_null}, tenant_id=root_tenant)
        self.assertEqual((got["code"], got["data"]["menuIds"]), (0, [None]), got)
        page = api("GET", "/system/tenant-package/page", query={"pageNo": 1, "pageSize": 10, "name": "e2e 历史混 " + suffix},
                   tenant_id=root_tenant)
        self.assertEqual(page["code"], 0, page)
        self.assertEqual([sorted(row["menuIds"], key=lambda x: (x is not None, x)) for row in page["data"]["list"]],
                         [[None, menu]])
        simple = api("GET", "/system/tenant-package/simple-list", tenant_id=root_tenant)
        self.assertEqual(simple["code"], 0, simple)
        self.assertIn({"id": only_null, "name": "e2e 历史空 " + suffix}, simple["data"])
        self.assertIn({"id": mixed, "name": "e2e 历史混 " + suffix}, simple["data"])

        # 租户的菜单范围只用有效编号：角色菜单分配按 [menu] 过滤
        tenant_id = tenant_on_package(mixed, "e2e-历史混-" + suffix)
        _, _, username, password = granted_user(tenant_id, ["system:permission:assign-role-menu"])
        token = login_token(tenant_id, username, password)
        role_id = create_role(tenant_id, "e2e_hist_" + suffix)
        self.assertEqual(api("POST", "/system/permission/assign-role-menu", {"roleId": int(role_id), "menuIds": [menu]},
                             token=token, tenant_id=tenant_id), ok(True))
        self.assertEqual(role_menus(role_id), [menu])
        # 请求也含 null：null 成员通过租户菜单过滤（套餐里有 null），Java 插入 menu_id 为 NULL 失败整体回滚，这里按系统异常
        # 且不改角色菜单；不含 null 的请求照常（上面已分配）
        self.assertEqual(api("POST", "/system/permission/assign-role-menu", {"roleId": int(role_id), "menuIds": [menu, None]},
                             token=token, tenant_id=tenant_id), SYSTEM_ERROR)
        self.assertEqual(role_menus(role_id), [menu])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role_menu WHERE role_id = {role_id};"), 1)
        # 套餐只有有效编号时，请求里的 null 被租户菜单过滤掉（Java contains 为 false），照常分配
        clean = new_package(root_tenant, "e2e 历史净 " + suffix, [menu])
        clean_tenant = tenant_on_package(clean, "e2e-历史净-" + suffix)
        _, _, clean_user, clean_password = granted_user(clean_tenant, ["system:permission:assign-role-menu"])
        clean_role = create_role(clean_tenant, "e2e_hist_clean_" + suffix)
        self.assertEqual(api("POST", "/system/permission/assign-role-menu",
                             {"roleId": int(clean_role), "menuIds": [menu, None]},
                             token=login_token(clean_tenant, clean_user, clean_password), tenant_id=clean_tenant), ok(True))
        self.assertEqual(role_menus(clean_role), [menu])

        # 在含 null 的套餐上创建租户：Java 插入 menu_id 为 NULL 的角色菜单失败整体回滚，这里按系统异常且不写库
        name = "e2e-历史空租户-" + suffix
        tenant = {"name": name, "contactName": "c", "status": 0, "packageId": only_null, "expireTime": 4070908800000,
                  "accountCount": 5, "username": "e2ehn" + suffix, "password": "pass1234"}
        self.assertEqual(api("POST", "/system/tenant/create", tenant, tenant_id=root_tenant), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 0)


class ExplicitIdTest(unittest.TestCase):
    """请求里的 id 照写；同一编号再建（业务键不同）主键冲突按系统异常；不带 id 时自增。PostgreSQL 上 Java 为
    IdType.INPUT + @KeySequence：序列值覆盖请求里的编号，同一编号再建照常成功（同 test_system_explicit_id.py）。"""
    maxDiff = None

    def test_create_keeps_requested_id(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        tenant_id, suffix = roomy_root_tenant(), tag()
        dict_type = "e2e_id_" + suffix
        self.assertEqual(api("POST", "/system/dict-type/create", {"name": "编号类型" + suffix, "type": dict_type,
                                                                  "status": 0}, tenant_id=tenant_id)["code"], 0)
        menu = int(create_menu("e2e 编号套餐菜单 " + suffix, f"e2e:{suffix}:idpkg", menu_type=3))
        package_id = new_package(tenant_id, "e2e 编号租户套餐 " + suffix, [menu])
        cases = [
            ("system_dept", "/system/dept", lambda s: {"name": "编号部门" + s, "sort": 1, "status": 0}),
            ("system_post", "/system/post", lambda s: {"name": "编号岗位" + s, "code": "id_" + s, "sort": 1, "status": 0}),
            ("system_dict_type", "/system/dict-type",
             lambda s: {"name": "编号字典" + s, "type": "e2e_idt_" + s, "status": 0}),
            ("system_dict_data", "/system/dict-data",
             lambda s: {"sort": 1, "label": "编号" + s, "value": "v" + s, "dictType": dict_type, "status": 0}),
            ("system_role", "/system/role", lambda s: {"name": "编号角色" + s, "code": "id_" + s, "sort": 1, "status": 0}),
            ("system_menu", "/system/menu",
             lambda s: {"name": "编号菜单" + s, "permission": f"e2e:{s}:id", "type": 3, "sort": 1, "parentId": 0,
                        "status": 0}),
            ("system_users", "/system/user",
             lambda s: {"username": "e2eid" + s, "nickname": "编号用户", "password": "pass1234"}),
            ("system_tenant_package", "/system/tenant-package",
             lambda s: {"name": "e2e 编号套餐 " + s, "status": 0, "menuIds": [menu]}),
            # 租户主键冲突时整个创建事务回滚，不留下新租户的管理员用户（下面单独断言）
            ("system_tenant", "/system/tenant",
             lambda s: {"name": "e2e-编号租户-" + s, "contactName": "c", "status": 0, "packageId": package_id,
                        "expireTime": 4070908800000, "accountCount": 5, "username": "e2eidt" + s,
                        "password": "pass1234"}),
        ]
        for table, base, body in cases:
            with self.subTest(table=table):
                wanted = count(f"SELECT COALESCE(MAX(id), 0) FROM {table};") + 1000 + secrets.randbelow(1000)
                first = body(suffix + "a")
                if is_postgres():
                    generated = []
                    for item, requested in ((first, wanted), (body(suffix + "b"), wanted), (body(suffix + "c"), None),
                                            (body(suffix + "d"), 0)):
                        payload = dict(item) if requested is None else {**item, "id": requested}
                        created = api("POST", base + "/create", payload, tenant_id=tenant_id)
                        self.assertEqual(created["code"], 0, created)
                        self.assertNotIn(created["data"], (0, wanted))
                        self.assertEqual(count(f"SELECT COUNT(*) FROM {table} WHERE id = {created['data']};"), 1)
                        generated.append(created["data"])
                    self.assertEqual(len(set(generated)), 4, generated)
                    self.assertEqual(count(f"SELECT COUNT(*) FROM {table} WHERE id = {wanted};"), 0)
                    continue
                self.assertEqual(api("POST", base + "/create", {**first, "id": wanted}, tenant_id=tenant_id), ok(wanted))
                got = api("GET", base + "/get", query={"id": wanted}, tenant_id=tenant_id)["data"]
                self.assertEqual(got["id"], wanted)
                self.assertEqual(count(f"SELECT COUNT(*) FROM {table} WHERE id = {wanted};"), 1)
                # 同一编号、不同业务键：主键冲突
                self.assertEqual(api("POST", base + "/create", {**body(suffix + "b"), "id": wanted}, tenant_id=tenant_id),
                                 SYSTEM_ERROR)
                if table == "system_tenant":
                    self.assertEqual(count("SELECT COUNT(*) FROM system_users WHERE username = "
                                           f"{sql_string('e2eidt' + suffix + 'b')};"), 0)
                # 不带 id、id 为 0：自增
                auto = api("POST", base + "/create", body(suffix + "c"), tenant_id=tenant_id)
                self.assertEqual(auto["code"], 0, auto)
                zero = api("POST", base + "/create", {**body(suffix + "d"), "id": 0}, tenant_id=tenant_id)
                self.assertEqual(zero["code"], 0, zero)
                self.assertNotIn(zero["data"], (0, wanted, auto["data"]))


class DeleteAuditTest(unittest.TestCase):
    """一个管理员创建、另一个管理员删除，核对主行的审计列（与操作日志无关）。"""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant_id, cls.creator = roomy_root_tenant(), root_admin()["user_id"]
        username, password = "e2edel" + tag(), "pass1234"
        cls.deleter = create_admin(cls.tenant_id, username, password)
        cls.token = login_token(cls.tenant_id, username, password)

    def create(self, path, body):
        result = api("POST", path, body, tenant_id=self.tenant_id)
        self.assertEqual(result["code"], 0, result)
        return result["data"]

    def delete(self, path, **query):
        self.assertEqual(api("DELETE", path, token=self.token, tenant_id=self.tenant_id, query=query), ok(True))

    def test_database_clock_differs_from_app_zone(self):
        """前提：库会话时区不是服务端时区（Asia/Shanghai，+08:00）。这样列上的 ON UPDATE CURRENT_TIMESTAMP 写出的时间与
        应用时钟相差整数个小时，下面的 update_time 断言能区分「应用显式写入」与「依赖列默认」。"""
        assert_db_zone_differs(self)

    @staticmethod
    def backdate(table, row_id):
        """删除前把 update_time 改到 2000 年（显式赋值，不触发 ON UPDATE）：删除没有写 update_time 时断言会失败。"""
        run_sql(f"UPDATE {table} SET update_time = '2000-01-01 00:00:00' WHERE id = {row_id};")

    def assert_deleted_by_deleter(self, table, row_id):
        creator, updater, deleted, lag = run_sql(
            f"SELECT creator, updater, deleted + 0, {app_lag('update_time')} FROM {table} WHERE id = {row_id};")[0]
        self.assertEqual((creator, updater, deleted), (str(self.creator), str(self.deleter), "1"), table)
        # update_time 是删除时应用时钟（Asia/Shanghai）的当前时间：比此刻早不超过 5 分钟，不在未来（容差见 CLOCK_LAG_RANGE）
        self.assertIn(int(lag), CLOCK_LAG_RANGE, table)

    def check(self, table, prefix, make):
        """单删与批删各一次。"""
        single = make("s")
        self.backdate(table, single)
        self.delete(prefix + "/delete", id=single)
        self.assert_deleted_by_deleter(table, single)
        first, second = make("b1"), make("b2")
        self.backdate(table, first)
        self.backdate(table, second)
        self.delete(prefix + "/delete-list", ids=f"{first},{second}")
        self.assert_deleted_by_deleter(table, first)
        self.assert_deleted_by_deleter(table, second)

    def test_dept_post_dict_data_config(self):
        suffix = tag()
        self.check("system_dept", "/system/dept",
                   lambda k: self.create("/system/dept/create", {"name": f"审计部门{suffix}{k}", "sort": 1, "status": 0}))
        self.check("system_post", "/system/post",
                   lambda k: self.create("/system/post/create", {"name": f"审计岗位{suffix}{k}", "code": f"a{suffix}{k}",
                                                                 "sort": 1, "status": 0}))
        dict_type = "e2e_audit_" + suffix
        self.create("/system/dict-type/create", {"name": "审计字典" + suffix, "type": dict_type, "status": 0})
        self.check("system_dict_data", "/system/dict-data",
                   lambda k: self.create("/system/dict-data/create", {"sort": 1, "label": k, "value": k,
                                                                      "dictType": dict_type, "status": 0}))
        self.check("infra_config", "/infra/config",
                   lambda k: self.create("/infra/config/create", {"category": "e2e", "name": "审计" + k,
                                                                  "key": f"e2e.audit.{suffix}.{k}", "value": "v",
                                                                  "visible": True}))

    def test_role_menu_user(self):
        suffix = tag()
        self.check("system_role", "/system/role",
                   lambda k: self.create("/system/role/create", {"name": f"审计角色{suffix}{k}", "code": f"a{suffix}{k}",
                                                                 "sort": 1, "status": 0}))
        self.check("system_menu", "/system/menu",
                   lambda k: self.create("/system/menu/create", {"name": f"审计菜单{suffix}{k}", "type": 3, "sort": 1,
                                                                 "parentId": 0, "status": 0,
                                                                 "permission": f"e2e:{suffix}:{k}"}))
        self.check("system_users", "/system/user",
                   lambda k: self.create("/system/user/create", {"username": f"e2ea{suffix}{k}", "nickname": "审计",
                                                                 "password": "pass1234"}))

    def test_tenant_and_package(self):
        suffix = tag()
        menu = int(create_menu("e2e 审计套餐 " + suffix, f"e2e:{suffix}:audit", menu_type=3))
        self.check("system_tenant_package", "/system/tenant-package",
                   lambda k: self.create("/system/tenant-package/create", {"name": f"e2e 审计套餐 {suffix}{k}",
                                                                           "status": 0, "menuIds": [menu]}))
        package_id = new_package(self.tenant_id, "e2e 审计租户套餐 " + suffix, [menu])
        self.check("system_tenant", "/system/tenant",
                   lambda k: self.create("/system/tenant/create", {
                       "name": f"e2e-audit-{suffix}{k}", "contactName": "c", "status": 0, "packageId": package_id,
                       "expireTime": 4070908800000, "accountCount": 5, "username": f"e2eat{suffix}{k}",
                       "password": "pass1234"}))

    def test_dict_type_keeps_native_delete(self):
        """DictTypeMapper#updateToDelete 是原生 UPDATE（deleted、deleted_time），不经 MyBatis-Plus 填充。"""
        suffix = tag()
        type_id = self.create("/system/dict-type/create", {"name": "原生删除" + suffix, "type": "e2e_nd_" + suffix,
                                                           "status": 0})
        self.delete("/system/dict-type/delete", id=type_id)
        creator, updater, deleted = run_sql(
            f"SELECT creator, updater, deleted + 0 FROM system_dict_type WHERE id = {type_id};")[0]
        self.assertEqual((creator, updater, deleted), (str(self.creator), str(self.creator), "1"))


class OAuth2DeleteAuditTest(unittest.TestCase):
    """OAuth2TokenServiceImpl 的删除方式决定是否填充：访问令牌 deleteById、过期刷新令牌 deleteById、removeAdminUserTokens
    的 deleteByIds 填充 update_time（应用时钟）与 updater（有登录用户时）；登出的 deleteByRefreshToken 是 delete(Wrapper)，
    不填充，update_time 由列的 ON UPDATE 按库时区写入。库时区与服务端时区不同（DeleteAuditTest 第一条用例的前提）。"""
    maxDiff = None

    def setUp(self):
        assert_db_zone_differs(self)

    def login_pair(self, tenant_id, username, password):
        body = login(username, password, headers={"tenant-id": str(tenant_id)})
        self.assertEqual(body["code"], 0, body)
        access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
        # 回拨两行的 update_time 与 updater（显式赋值不触发 ON UPDATE），删除没有改写时断言会失败
        run_sql(f"UPDATE system_oauth2_access_token SET update_time = '2000-01-01 00:00:00', updater = 'e2e-before' "
                f"WHERE access_token = {sql_string(access)}; "
                f"UPDATE system_oauth2_refresh_token SET update_time = '2000-01-01 00:00:00', updater = 'e2e-before' "
                f"WHERE refresh_token = {sql_string(refresh)};")
        return access, refresh

    @staticmethod
    def audit(table, column, token):
        """(updater, deleted, 距应用时钟的秒数, 距库时钟的秒数)。"""
        return run_sql(f"SELECT updater, deleted + 0, {app_lag('update_time')}, {db_lag('update_time')} "
                       f"FROM {table} WHERE {column} = {sql_string(token)};")[0]

    def assert_filled(self, table, column, token, updater):
        got_updater, deleted, app_lag, _ = self.audit(table, column, token)
        self.assertEqual((got_updater, deleted), (updater, "1"), table)
        self.assertIn(int(app_lag), CLOCK_LAG_RANGE, table)

    def test_logout(self):
        tenant_id, suffix = roomy_root_tenant(), tag()
        username = "e2eoal" + suffix
        user_id = create_user(tenant_id, username, "pass1234")
        access, refresh = self.login_pair(tenant_id, username, "pass1234")
        self.assertEqual(request("POST", "/admin-api/system/auth/logout", headers=bearer(access, tenant_id)), ok(True))
        # 访问令牌：deleteById，updater 为登出的用户（请求带着它的令牌）
        self.assert_filled("system_oauth2_access_token", "access_token", access, str(user_id))
        # 刷新令牌：delete(Wrapper)，updater 不变，update_time 是库时钟（与应用时钟相差时区差）。PostgreSQL 的
        # update_time 没有 ON UPDATE，delete(Wrapper) 不改它，保持回拨的 2000 年（Java 在 PostgreSQL 上同样不填充）
        updater, deleted, _, lag = self.audit("system_oauth2_refresh_token", "refresh_token", refresh)
        self.assertEqual((updater, deleted), ("e2e-before", "1"))
        if is_postgres() or is_sqlserver():
            self.assertEqual(run_sql("SELECT update_time FROM system_oauth2_refresh_token "
                                     f"WHERE refresh_token = {sql_string(refresh)};")[0][0], "2000-01-01 00:00:00")
        else:
            self.assertIn(int(lag), CLOCK_LAG_RANGE)

    def test_disable_user(self):
        tenant_id, suffix = roomy_root_tenant(), tag()
        username = "e2eoad" + suffix
        user_id = create_user(tenant_id, username, "pass1234")
        access, refresh = self.login_pair(tenant_id, username, "pass1234")
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": int(user_id), "status": 1}, tenant_id=tenant_id),
                         ok(True))
        # removeAdminUserTokens：访问令牌逐个 deleteById、刷新令牌 deleteByIds，updater 为操作的管理员
        operator = str(root_admin()["user_id"])
        self.assert_filled("system_oauth2_access_token", "access_token", access, operator)
        self.assert_filled("system_oauth2_refresh_token", "refresh_token", refresh, operator)

    def test_expired_refresh_token(self):
        tenant_id, suffix = roomy_root_tenant(), tag()
        username = "e2eoae" + suffix
        create_user(tenant_id, username, "pass1234")
        access, refresh = self.login_pair(tenant_id, username, "pass1234")
        run_sql(f"UPDATE system_oauth2_refresh_token SET expires_time = '2000-01-01 00:00:00', "
                f"update_time = '2000-01-01 00:00:00' WHERE refresh_token = {sql_string(refresh)};")
        out = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                      headers={"tenant-id": str(tenant_id)})
        self.assertEqual(out, error(401, "刷新令牌已过期"))
        # Java 9be291b8 双库实跑：匿名刷新过期时两次 deleteById 均填充应用时间，updater 写为 SQL NULL。
        self.assert_filled("system_oauth2_access_token", "access_token", access, "NULL")
        self.assert_filled("system_oauth2_refresh_token", "refresh_token", refresh, "NULL")

    def test_expired_refresh_token_with_login_user(self):
        """刷新接口带着有效的访问令牌：TokenAuthenticationFilter 解析出登录用户，过期分支的 deleteById 写入它。"""
        tenant_id, suffix = roomy_root_tenant(), tag()
        username = "e2eoaw" + suffix
        user_id = create_user(tenant_id, username, "pass1234")
        access, refresh = self.login_pair(tenant_id, username, "pass1234")
        run_sql(f"UPDATE system_oauth2_refresh_token SET expires_time = '2000-01-01 00:00:00', "
                f"update_time = '2000-01-01 00:00:00' WHERE refresh_token = {sql_string(refresh)};")
        out = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                      headers=bearer(access, tenant_id))
        self.assertNotEqual(out["code"], 0, out)
        self.assert_filled("system_oauth2_access_token", "access_token", access, str(user_id))
        self.assert_filled("system_oauth2_refresh_token", "refresh_token", refresh, str(user_id))

    def test_delete_users(self):
        """删除用户（单删、批删）同样经 removeAdminUserTokens：updater 为操作的管理员。"""
        tenant_id, suffix = roomy_root_tenant(), tag()
        operator = str(root_admin()["user_id"])
        pairs = {}
        for name in ("e2eoa1" + suffix, "e2eoa2" + suffix, "e2eoa3" + suffix):
            user_id = int(create_user(tenant_id, name, "pass1234"))
            pairs[user_id] = self.login_pair(tenant_id, name, "pass1234")
        first, second, third = pairs
        self.assertEqual(api("DELETE", "/system/user/delete", query={"id": first}, tenant_id=tenant_id), ok(True))
        self.assertEqual(api("DELETE", "/system/user/delete-list", query={"ids": f"{second},{third}"},
                             tenant_id=tenant_id), ok(True))
        for access, refresh in pairs.values():
            self.assert_filled("system_oauth2_access_token", "access_token", access, operator)
            self.assert_filled("system_oauth2_refresh_token", "refresh_token", refresh, operator)

    def test_disable_user_deletes_codes(self):
        """授权码（直接写库）：removeAdminUserTokens 的 deleteByIds 填充；已删除的不改写。"""
        tenant_id, suffix = roomy_root_tenant(), tag()
        user_id = create_user(tenant_id, "e2eoac" + suffix, "pass1234")
        codes = {}
        for deleted in (0, 1):
            code = f"e2e{suffix}{deleted}"
            run_sql("INSERT INTO system_oauth2_code (user_id, user_type, code, client_id, expires_time, updater, "
                    f"update_time, deleted, tenant_id) VALUES ({user_id}, 2, {sql_string(code)}, 'default', "
                    f"'2099-01-01 00:00:00', 'e2e-before', '2000-01-01 00:00:00', {deleted}, {tenant_id});")
            codes[deleted] = code
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": int(user_id), "status": 1}, tenant_id=tenant_id),
                         ok(True))
        self.assert_filled("system_oauth2_code", "code", codes[0], str(root_admin()["user_id"]))
        self.assertEqual(run_sql(f"SELECT updater, deleted + 0, update_time FROM system_oauth2_code "
                                 f"WHERE code = {sql_string(codes[1])};"), [["e2e-before", "1", "2000-01-01 00:00:00"]])


def bad_time_ranges(path, name, start, end):
    """第三项不合法的三种写法与 Spring 6.2.19 的回显：逗号写法为整个原值，重复参数为第一个值（目标元素类型不带注解），
    下标写法为该项（属性名带下标，目标类型带注解）。"""
    # hand_datetime_java_probe.tsv：下标绑定按各分页 VO 字段的声明顺序回显注解。
    schema = "@io.swagger.v3.oas.annotations.media.Schema"
    date = "@org.springframework.format.annotation.DateTimeFormat"
    date_first = path in ("/system/dict-type/page", "/system/tenant/page", "/system/tenant-package/page",
                          "/infra/api-error-log/page")
    annotations = f"{date} {schema}" if date_first else f"{schema} {date}"
    whole = f"to required type 'java.time.LocalDateTime[]' for property '{name}'; Failed to convert from type " \
            "[java.lang.String] to type [java.time.LocalDateTime] for value "
    return (
        ({name: f"{start},{end},bad"}, f"type 'java.lang.String' {whole}[{start},{end},bad]"),
        ({name: [start, end, "bad"]}, f"type 'java.lang.String[]' {whole}[{start}]"),
        ({f"{name}[0]": start, f"{name}[1]": end, f"{name}[2]": "bad"},
         f"type 'java.lang.String' to required type 'java.time.LocalDateTime' for property '{name}[2]'; Failed to "
         f"convert from type [java.lang.String] to type [{annotations} "
         "java.time.LocalDateTime] for value [bad]"),
    )


class PageTimeRangeTest(unittest.TestCase):
    """ConfigPageReqVO、DictTypePageReqVO 的 createTime（LocalDateTime[]）：逗号、重复参数、qs 下标三种写法。"""
    maxDiff = None

    def test_config_and_dict_type(self):
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        key, dict_type = f"e2e.range.{suffix}", "e2e_range_" + suffix
        config_id = api("POST", "/infra/config/create", {"category": "e2e", "name": "区间", "key": key, "value": "v",
                                                          "visible": True}, tenant_id=tenant_id)["data"]
        type_id = api("POST", "/system/dict-type/create", {"name": "区间" + suffix, "type": dict_type, "status": 0},
                      tenant_id=tenant_id)["data"]
        start, end, early = "2000-01-01 00:00:00", "2099-01-01 00:00:00", "2000-01-02 00:00:00"
        for path, query, row_id in (("/infra/config/page", {"key": key}, config_id),
                                    ("/system/dict-type/page", {"type": dict_type}, type_id)):
            base = {"pageNo": 1, "pageSize": 10, **query}
            with self.subTest(path=path):
                for bad, shown in bad_time_ranges(path, "createTime", start, end):
                    body = api("GET", path, tenant_id=tenant_id, query={**base, **bad})
                    self.assertEqual(body["code"], 400, (bad, body))
                    self.assertEqual(body, invalid("Failed to convert property value of " + shown))
                # 第三项合法：只按前两项过滤
                hit = api("GET", path, tenant_id=tenant_id, query={**base, "createTime": [start, end, early]})["data"]
                self.assertEqual([row["id"] for row in hit["list"]], [row_id])
                miss = api("GET", path, tenant_id=tenant_id,
                           query={**base, "createTime[0]": start, "createTime[1]": early, "createTime[2]": end})
                self.assertEqual(miss, ok({"list": [], "total": 0}))

    def test_every_page_with_time_range(self):
        """其余带 LocalDateTime[] 的分页请求对象同样先转换全部项：三种写法的第三项不合法都是参数错误。"""
        tenant_id = root_admin()["tenant_id"]
        start, end = "2000-01-01 00:00:00", "2099-01-01 00:00:00"
        pages = (("/system/role/page", "createTime"), ("/system/user/page", "createTime"),
                 ("/system/tenant/page", "createTime"), ("/system/tenant-package/page", "createTime"),
                 ("/system/login-log/page", "createTime"), ("/system/operate-log/page", "createTime"),
                 ("/infra/api-access-log/page", "beginTime"), ("/infra/api-error-log/page", "exceptionTime"))
        for path, name in pages:
            base = {"pageNo": 1, "pageSize": 10}
            for bad, shown in bad_time_ranges(path, name, start, end):
                with self.subTest(path=path, bad=sorted(bad)):
                    body = api("GET", path, tenant_id=tenant_id, query={**base, **bad})
                    self.assertEqual(body["code"], 400, body)
                    self.assertEqual(body, invalid("Failed to convert property value of " + shown))
            ok_body = api("GET", path, tenant_id=tenant_id, query={**base, name: [start, end, start]})
            self.assertEqual(ok_body["code"], 0, (path, ok_body))

    def test_index_beyond_auto_grow_limit(self):
        """Spring DataBinder autoGrowCollectionLimit 256：下标 255 照常；≥ 256 时先转换该项，不合法是参数错误，合法（含空串）
        转换后 Array.set 越界，InvalidPropertyException 按系统异常。"""
        tenant_id, start = root_admin()["tenant_id"], "2000-01-01 00:00:00"
        base = {"pageNo": 1, "pageSize": 10}
        self.assertEqual(api("GET", "/system/role/page", tenant_id=tenant_id,
                             query={**base, "createTime[0]": start, "createTime[255]": start})["code"], 0)
        for value in (start, ""):
            self.assertEqual(api("GET", "/system/role/page", tenant_id=tenant_id,
                                 query={**base, "createTime[256]": value}), SYSTEM_ERROR, repr(value))
        bad = api("GET", "/system/role/page", tenant_id=tenant_id, query={**base, "createTime[300]": "bad"})
        self.assertEqual(bad["code"], 400, bad)
        self.assertIn("for property 'createTime[300]'", bad["msg"])
        self.assertIn("for value [bad]", bad["msg"])

    def test_index_parsed_by_integer_parse_int(self):
        """下标按 Integer#parseInt：前导零、正号照常绑定；负下标、非整数及超出 int 的下标均返回系统异常，
        即使负下标的值也不合法（Java 9be291b8 双库实跑）。"""
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        role_id = int(create_role(tenant_id, "e2e_idx_" + suffix))
        start, early = "2000-01-01 00:00:00", "2000-01-02 00:00:00"
        base = {"pageNo": 1, "pageSize": 10, "code": "e2e_idx_" + suffix}
        page = api("GET", "/system/role/page", tenant_id=tenant_id, query={**base, "createTime[0]": start})["data"]
        self.assertEqual([row["id"] for row in page["list"]], [role_id])
        # 第二项（下标 1）是结束时间：被绑定时角色落在区间外
        for query in ({"createTime[0]": start, "createTime[01]": early},
                      {"createTime[0]": start, "createTime[+1]": early},
                      {"createTime[0]": start, "createTime['1']": early}):
            self.assertEqual(api("GET", "/system/role/page", tenant_id=tenant_id, query={**base, **query}),
                             ok({"list": [], "total": 0}), query)
        for query in ({"createTime[-1]": start}, {"createTime[-1]": "bad"}, {"createTime[x]": start},
                      {"createTime[2147483648]": "bad"}, {"createTime[ 1]": start}):
            self.assertEqual(api("GET", "/system/role/page", tenant_id=tenant_id, query={**base, **query}),
                             SYSTEM_ERROR, query)

    def test_whitespace_and_empty_array_indices(self):
        """逗号写法各段 String#trim；重复参数与下标写法不去空白；`name[]` 只在没有 `name` 时生效。"""
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        role_id = int(create_role(tenant_id, "e2e_ws_" + suffix))
        start, future = "2000-01-01 00:00:00", "2099-01-01 00:00:00"
        base = {"pageNo": 1, "pageSize": 10, "code": "e2e_ws_" + suffix}

        def page(query):
            return api("GET", "/system/role/page", tenant_id=tenant_id, query={**base, **query})

        self.assertEqual([row["id"] for row in page({"createTime": f" {start} , {future} "})["data"]["list"]], [role_id])
        for query in ({"createTime": [start, f" {future}"]}, {"createTime[0]": f" {start} "}):
            self.assertEqual(page(query)["code"], 400, query)
        self.assertEqual([row["id"] for row in page({"createTime[]": [start, future]})["data"]["list"]], [role_id])
        # 有 createTime 时 createTime[] 被丢弃
        self.assertEqual(page({"createTime": f"{start},{future}", "createTime[]": "bad"})["code"], 0)


class AssignUserRoleNullTest(unittest.TestCase):
    maxDiff = None

    def test_whole_null_revokes_and_null_member_rejects(self):
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        user_id = int(create_user(tenant_id, "e2eaur" + suffix, "pass1234"))
        role_1 = int(create_role(tenant_id, "e2e_aur1_" + suffix))
        role_2 = int(create_role(tenant_id, "e2e_aur2_" + suffix))

        def roles():
            return api("GET", "/system/permission/list-user-roles", query={"userId": user_id}, tenant_id=tenant_id)["data"]

        self.assertEqual(api("POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": [role_1, role_2]},
                             tenant_id=tenant_id), ok(True))
        self.assertEqual(sorted(roles()), sorted([role_1, role_2]))
        # 整体为 null：按空集合撤回全部角色
        self.assertEqual(api("POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": None},
                             tenant_id=tenant_id), ok(True))
        self.assertEqual(roles(), [])
        # 含 null 成员：整体拒绝，不新增 role_2
        self.assertEqual(api("POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": [role_1]},
                             tenant_id=tenant_id), ok(True))
        self.assertEqual(api("POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": [role_2, None]},
                             tenant_id=tenant_id), SYSTEM_ERROR)
        self.assertEqual(roles(), [role_1])


class DuplicateNameTest(unittest.TestCase):
    """原表没有名称唯一索引，Java 留下的同名记录：selectOne 匹配两行时 TooManyResultsException。"""
    maxDiff = None

    def test_tenant_name(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu = int(create_menu("e2e 同名 " + suffix, f"e2e:{suffix}:dup", menu_type=3))
        package_id = new_package(root_tenant, "e2e 同名租户套餐 " + suffix, [menu])
        name = "e2e-同名-" + suffix
        smaller = int(tenant_on_package(package_id, name))
        tenant_on_package(package_id, name)
        update = {"id": smaller, "name": name, "contactName": "改了", "status": 0, "packageId": package_id,
                  "expireTime": 4070908800000, "accountCount": 100}
        self.assertEqual(api("PUT", "/system/tenant/update", update, tenant_id=root_tenant), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT contact_name FROM system_tenant WHERE id = {smaller};"), [["e2e"]])
        create = {**update, "id": None, "username": "e2edup" + suffix, "password": "pass1234"}
        self.assertEqual(api("POST", "/system/tenant/create", create, tenant_id=root_tenant), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 2)

    def test_package_name(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        name = "e2e 同名套餐 " + suffix
        smaller = int(insert_package(name, "[]"))
        insert_package(name, "[]")
        self.assertEqual(api("PUT", "/system/tenant-package/update",
                             {"id": smaller, "name": name, "status": 0, "remark": "改了", "menuIds": []},
                             tenant_id=root_tenant), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT remark FROM system_tenant_package WHERE id = {smaller};"), [[""]])
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": name, "status": 0, "menuIds": []},
                             tenant_id=root_tenant), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant_package WHERE name = {sql_string(name)};"), 2)


class ExpireTimeBoundaryTest(unittest.TestCase):
    maxDiff = None

    def test_blank_and_offset(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu = int(create_menu("e2e 边界 " + suffix, f"e2e:{suffix}:edge", menu_type=3))
        package_id = new_package(root_tenant, "e2e 边界套餐 " + suffix, [menu])
        base = {"name": "e2e-edge-" + suffix, "contactName": "c", "status": 0, "packageId": package_id,
                "expireTime": 4070908800000, "accountCount": 5, "username": "e2eedge" + suffix, "password": "pass1234"}
        # 只含 hutool 空白字符（全角空格等）：缺值，@NotNull 报参数错误（创建、修改相同）
        for blank in ("\u3000", " \u3000\t", "\u00a0"):
            self.assertEqual(api("POST", "/system/tenant/create", {**base, "expireTime": blank}, tenant_id=root_tenant),
                             invalid("过期时间不能为空"), repr(blank))
        tenant_id = api("POST", "/system/tenant/create", base, tenant_id=root_tenant)["data"]
        update = {**base, "id": tenant_id, "username": None, "password": None}
        self.assertEqual(api("PUT", "/system/tenant/update", {**update, "expireTime": "\u3000"}, tenant_id=root_tenant),
                         invalid("过期时间不能为空"))
        # ISO 偏移超过 ±18:00：解析失败，按系统异常且不改库
        for offset in ("+18:01", "-18:01", "+18:00:01"):
            self.assertEqual(api("PUT", "/system/tenant/update", {**update, "expireTime": "2099-01-01T00:00:00" + offset},
                                 tenant_id=root_tenant), SYSTEM_ERROR, offset)
        # 创建时的 4070908800000 为 2099-01-01T00:00:00Z
        self.assertEqual(run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant_id};"),
                         [["2099-01-01 08:00:00"]])
        # ±18:00 合法：按服务端时区（Asia/Shanghai）存本地时间
        for offset, stored in (("+18:00", "2098-12-31 14:00:00"), ("-18:00", "2099-01-02 02:00:00")):
            self.assertEqual(api("PUT", "/system/tenant/update", {**update, "expireTime": "2099-01-01T00:00:00" + offset},
                                 tenant_id=root_tenant), ok(True))
            self.assertEqual(run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant_id};"), [[stored]])


class PackageDeleteConsistencyTest(PackageLockMixin, unittest.TestCase):
    """删除套餐（单删、批删）在事务里先对套餐行加排他锁再计数引用：正在创建租户的事务对套餐行持共享锁，删除等它提交后
    计数到新租户，报「套餐使用中」；反过来删除先提交时，创建租户读到套餐不存在。Java 先计数后删除，没有这一保证。"""
    maxDiff = None

    def test_delete_waits_for_tenant_creation(self):
        """single、list：等待中的事务是创建租户；switch：等待中的事务把已有租户换到该套餐（TenantServiceImpl#updateTenant）。"""
        if is_sqlserver():
            self.skipTest("SQL Server 的 UPDLOCK 与夹具共享锁相容，Java/Node 均不保证该并发断言")
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu = int(create_menu("e2e 删套餐 " + suffix, f"e2e:{suffix}:del", menu_type=3))
        for mode in ("single", "list", "switch"):
            with self.subTest(mode=mode):
                package_id = new_package(root_tenant, f"e2e 删套餐 {mode} {suffix}", [menu])
                spare = new_package(root_tenant, f"e2e 删套餐备 {mode} {suffix}", [menu])
                name = f"e2e-删套餐-{mode}-{suffix}"
                lock = f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR SHARE"
                if mode == "switch":
                    moving = tenant_on_package(spare, name)
                    gated = self.hold(lock, f"UPDATE system_tenant SET package_id = {package_id} WHERE id = {moving}")
                else:
                    gated = self.hold(lock, "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, "
                                  f"expire_time, account_count) VALUES ({sql_string(name)}, 'e2e', 0, '', {package_id}, "
                                  "'2099-01-01 00:00:00', 10)")
                if mode != "list":
                    body = self.contend(gated, lambda: api(
                        "DELETE", "/system/tenant-package/delete", query={"id": package_id}, tenant_id=root_tenant))
                else:
                    body = self.contend(gated, lambda: api(
                        "DELETE", "/system/tenant-package/delete-list", query={"ids": f"{spare},{package_id}"},
                        tenant_id=root_tenant))
                self.assertEqual(body, PACKAGE_USED)
                self.assertEqual(count("SELECT COUNT(*) FROM system_tenant_package WHERE deleted = b'0' "
                                       f"AND id IN ({package_id}, {spare});"), 2)

    def test_create_tenant_after_delete_commits(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu = int(create_menu("e2e 先删 " + suffix, f"e2e:{suffix}:first", menu_type=3))
        package_id = new_package(root_tenant, "e2e 先删套餐 " + suffix, [menu])
        gated = self.hold(f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR UPDATE; "
                      f"UPDATE system_tenant_package SET deleted = b'1' WHERE id = {package_id}", "SELECT 0")
        name = "e2e-先删-" + suffix
        body = self.contend(gated, lambda: api(
            "POST", "/system/tenant/create",
            {"name": name, "contactName": "c", "status": 0, "packageId": package_id,
             "expireTime": 4070908800000, "accountCount": 5, "username": "e2efd" + suffix, "password": "pass1234"},
            tenant_id=root_tenant))
        self.assertEqual(body, error(1002016000, "租户套餐不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 0)


if __name__ == "__main__":
    unittest.main()
