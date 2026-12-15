"""PHP System / Infra 第一组独立评审发现的修订回归（首批至第四阶段，review/php/System-Infra-*.md）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- 九个 create（Dept、Post、DictType、DictData、Menu、Role、AdminUser、Tenant、TenantPackage）都是
  `BeanUtils.toBean(createReqVO, XxxDO.class)` 后 insert：MyBatis-Plus AUTO 主键非 null 时写入该列，主键冲突
  （DuplicateKeyException）按系统异常；null 与 0 由 MySQL 自增。TenantServiceImpl#createTenant 在
  `TenantUtils.execute(tenant.getId(), ...)` 里建管理员角色与账号，都用实际写入的租户编号
- TenantMapper / TenantPackageMapper#selectByName 是 selectOne，多行时 TooManyResultsException（系统异常）
- TenantPackageDO.menuIds 是 JacksonTypeHandler 的 Set<Long>：历史 null 成员照读；assignRoleMenu 插入 menu_id 为 NULL 的
  system_role_menu 违反 NOT NULL，整个事务回滚；updateTenantPackage 用 CollUtil.isEqualList 比较新旧菜单
- StringListTypeHandler 用 CollUtil.join 写 websites（null 成员写成文本 null），validTenantWebsiteDuplicate 对 null 成员是
  `FIND_IN_SET(NULL, websites) > 0`，查不到行
- TimestampLocalDateTimeDeserializer：StrUtil.isBlank 为 null（@NotNull 报 400），含 T 按 ISO_DATE_TIME.parseBest
- Spring 6.2.19：@RequestParam 的 `name[]` 回退；LocalDateTime[] 查询字段转换数组每一项，Mapper 只用前两项

用例只新增数据、不改已有行，显式编号取 MAX(id) 之后约一百万的随机段；run.sh 每轮新建库、结束即删除容器，自增值推高不跨轮。
"""

import random
import unittest
import urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from e2e_support import (create_tenant, create_user, is_postgres, request, root_admin, run_sql, server_bool, server_env,
                          sql_string)
from test_auth_login import bearer
from test_infra_sse import Stream, compact, connected_id, new_admin
from test_system_admin import (SYSTEM_ERROR, api, count, create_dept, error, granted_user, invalid, login_token, ok,
                               tag)

SSE_ENABLED = server_bool("YUDAO_SSE_ENABLE", False)


def server_wall(*utc):
    """UTC 瞬间在服务时区（YUDAO_TIME_ZONE，未设置时 config/app.php 默认 Asia/Shanghai）的墙上时间，即 datetime 列的值。"""
    zone = ZoneInfo(server_env().get("YUDAO_TIME_ZONE") or "Asia/Shanghai")
    return datetime(*utc, tzinfo=timezone.utc).astimezone(zone).strftime("%Y-%m-%d %H:%M:%S")


def hash_set_order(values):
    """Java `new HashSet<Long>()` 逐个 add 后的遍历顺序（null 的 hash 为 0）；元素少于 13 个，容量 16。"""
    unique = list(dict.fromkeys(values))
    assert len(unique) <= 12

    def bucket(value):
        if value is None:
            return 0
        h = (value ^ (value >> 32)) & 0xFFFFFFFF
        return (h ^ (h >> 16)) & 15

    return [value for _, _, value in sorted((bucket(v), i, v) for i, v in enumerate(unique))]


def free_id(table):
    """取一段远离现有数据的编号，避免与同库其它用例的自增值相撞。"""
    current = int(run_sql(f"SELECT COALESCE(MAX(id), 0) FROM {table};")[-1][0])
    return current + 1_000_000 + random.randint(0, 900_000)


class Base(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant_id = self.root["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, **query):
        return api(method, path, body, tenant_id=self.tenant_id, query=query or None)

    def menu(self, name):
        return self.call("POST", "/system/menu/create", {"name": name, "type": 1, "sort": 1, "parentId": 0,
                                                         "path": "/e2e-" + tag(), "status": 0})["data"]

    def tenant_body(self, package_id, **overrides):
        suffix = tag()
        return {"name": "e2e-php-fix-" + suffix, "contactName": "联系人" + suffix, "status": 0, "websites": [],
                "packageId": package_id, "expireTime": 4070908800000, "accountCount": 5,
                "username": "e2efix" + suffix, "password": "pass1234", **overrides}

    def package(self, menu_ids, name=None):
        created = self.call("POST", "/system/tenant-package/create",
                            {"name": name or "e2e php 修订套餐 " + tag(), "status": 0, "menuIds": menu_ids})
        self.assertEqual(created["code"], 0, created)
        return created["data"]


class ExplicitIdTest(Base):
    """请求体带 id 时照写；返回、物理主键、关联行与操作日志都是同一个编号；主键冲突整体回滚。

    以上是 MySQL 自增主键的行为。PostgreSQL 上主键取 `表名_seq`（Java IdType.INPUT + @KeySequence，插入前覆盖），请求的
    编号不生效：只运行 test_postgres_sequence_overrides_requested_id，其余按跳过记录。
    """

    def setUp(self):
        postgres_case = self._testMethodName == "test_postgres_sequence_overrides_requested_id"
        if is_postgres() != postgres_case:
            self.skipTest("PostgreSQL 上请求体的 id 不生效（序列覆盖，同 Java）" if is_postgres()
                          else "只在 PostgreSQL 上运行")
        super().setUp()

    def test_postgres_sequence_overrides_requested_id(self):
        requested = free_id("system_post")
        ids = []
        for _ in range(2):
            body = {"name": "编号岗位" + tag(), "code": "explicit_" + tag(), "sort": 1, "status": 0, "id": requested}
            created = self.call("POST", "/system/post/create", body)
            self.assertEqual(created["code"], 0, created)
            self.assertNotEqual(created["data"], requested)
            self.assertEqual(run_sql(f"SELECT code FROM system_post WHERE id = {created['data']};"), [[body["code"]]])
            ids.append(created["data"])
        self.assertLess(ids[0], ids[1], "两次都取序列，同一个请求编号不冲突")
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {requested};"), 0)

    def check_route(self, table, path, body, key_column, key_of):
        requested = free_id(table)
        first = body(tag())
        self.assertEqual(self.call("POST", path, {**first, "id": requested}), ok(requested))
        self.assertEqual(run_sql(f"SELECT {key_column} FROM {table} WHERE id = {requested};"), [[key_of(first)]])
        # 同一编号、不同业务键：主键冲突按系统异常，原行不变，新业务键没有写入
        second = body(tag())
        self.assertEqual(self.call("POST", path, {**second, "id": requested}), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT {key_column} FROM {table} WHERE id = {requested};"), [[key_of(first)]])
        self.assertEqual(count(f"SELECT COUNT(*) FROM {table} WHERE {key_column} = {sql_string(key_of(second))};"), 0)
        # 省略、null、0：由数据库自增
        for value in ("omit", None, 0):
            payload = body(tag())
            if value != "omit":
                payload["id"] = value
            generated = self.call("POST", path, payload)["data"]
            self.assertIsInstance(generated, int)
            self.assertNotIn(generated, (requested, 0))
            self.assertEqual(run_sql(f"SELECT {key_column} FROM {table} WHERE id = {generated};"), [[key_of(payload)]])
        return requested

    def test_dept_post_dict_menu(self):
        dict_type = "explicit_" + self.suffix
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "编号字典类型" + self.suffix, "type": dict_type, "status": 0})["code"], 0)
        cases = {
            "dept": ("system_dept", "/system/dept/create", lambda s: {"name": "编号部门" + s, "sort": 1, "status": 0},
                     "name", lambda b: b["name"]),
            "post": ("system_post", "/system/post/create",
                     lambda s: {"name": "编号岗位" + s, "code": "explicit_" + s, "sort": 1, "status": 0},
                     "code", lambda b: b["code"]),
            "dict-type": ("system_dict_type", "/system/dict-type/create",
                          lambda s: {"name": "编号字典" + s, "type": "explicit_" + s, "status": 0},
                          "type", lambda b: b["type"]),
            "dict-data": ("system_dict_data", "/system/dict-data/create",
                          lambda s: {"sort": 1, "label": "标签" + s, "value": "v" + s, "dictType": dict_type, "status": 0},
                          "value", lambda b: b["value"]),
            "menu": ("system_menu", "/system/menu/create",
                     lambda s: {"name": "编号菜单" + s, "type": 1, "sort": 1, "parentId": 0, "path": "/e2e-" + s,
                                "status": 0},
                     "name", lambda b: b["name"]),
        }
        for name, (table, path, body, column, key_of) in cases.items():
            with self.subTest(route=name):
                self.check_route(table, path, body, column, key_of)

    def test_role_and_operate_log(self):
        requested = self.check_route(
            "system_role", "/system/role/create",
            lambda s: {"name": "编号角色" + s, "code": "explicit_" + s, "sort": 1, "status": 0}, "code", lambda b: b["code"])
        self.assertEqual(run_sql(f"SELECT tenant_id FROM system_role WHERE id = {requested};"), [[str(self.tenant_id)]])
        # 「创建角色」日志的 bizId 是请求的编号；冲突的那次回滚、不写日志
        logs = run_sql("SELECT biz_id, sub_type FROM system_operate_log WHERE type = 'SYSTEM 角色' "
                       f"AND biz_id = {requested} AND tenant_id = {self.tenant_id};")
        self.assertEqual(logs, [[str(requested), "创建角色"]])

    def test_user_posts_log_and_conflict_rollback(self):
        posts = [self.call("POST", "/system/post/create", {"name": f"编号用户岗{i}{self.suffix}", "code": f"eu{i}{self.suffix}",
                                                            "sort": i, "status": 0})["data"] for i in range(2)]
        requested = free_id("system_users")
        nickname = "编号用户" + self.suffix
        user = {"username": "e2eid" + self.suffix, "nickname": nickname, "password": "pass1234", "postIds": posts}
        self.assertEqual(self.call("POST", "/system/user/create", {**user, "id": requested}), ok(requested))
        self.assertEqual(run_sql(f"SELECT username, tenant_id FROM system_users WHERE id = {requested};"),
                         [[user["username"], str(self.tenant_id)]])
        self.assertEqual(sorted(int(row[0]) for row in run_sql(
            f"SELECT post_id FROM system_user_post WHERE user_id = {requested} AND deleted = b'0';")), sorted(posts))
        self.assertEqual(run_sql("SELECT sub_type FROM system_operate_log WHERE type = 'SYSTEM 用户' "
                                 f"AND biz_id = {requested};"), [["创建用户"]])

        # 主键冲突：用户行、岗位关联、日志都不留下
        other = {"username": "e2eid2" + self.suffix, "nickname": "冲突用户" + self.suffix, "password": "pass1234",
                 "postIds": posts[:1], "id": requested}
        self.assertEqual(self.call("POST", "/system/user/create", other), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(other['username'])};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_user_post WHERE user_id = {requested};"), 2)
        self.assertEqual(count("SELECT COUNT(*) FROM system_operate_log WHERE type = 'SYSTEM 用户' "
                               f"AND action LIKE {sql_string('%冲突用户' + self.suffix + '%')};"), 0)

    def test_tenant_and_package(self):
        menus = [self.menu("编号租户菜单" + tag()) for _ in range(2)]
        package_requested = free_id("system_tenant_package")
        self.assertEqual(self.package_create(menus, package_requested), ok(package_requested))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant_package WHERE id = {package_requested};"), 1)
        self.assertEqual(self.package_create([], package_requested), SYSTEM_ERROR)

        requested = free_id("system_tenant")
        body = self.tenant_body(package_requested, id=requested)
        self.assertEqual(self.call("POST", "/system/tenant/create", body), ok(requested))
        # 管理员账号、角色、角色菜单、用户角色、联系人都在请求的租户编号下
        contact = run_sql(f"SELECT contact_user_id, package_id FROM system_tenant WHERE id = {requested};")
        self.assertEqual(contact[0][1], str(package_requested))
        admin = run_sql(f"SELECT id, tenant_id FROM system_users WHERE username = {sql_string(body['username'])};")
        self.assertEqual(admin, [[contact[0][0], str(requested)]])
        role = run_sql(f"SELECT id FROM system_role WHERE tenant_id = {requested} AND code = 'tenant_admin';")
        self.assertEqual(len(role), 1)
        self.assertEqual(sorted(int(row[0]) for row in run_sql(
            f"SELECT menu_id FROM system_role_menu WHERE role_id = {role[0][0]} AND tenant_id = {requested};")),
            sorted(menus))
        self.assertEqual(run_sql(f"SELECT user_id, tenant_id FROM system_user_role WHERE role_id = {role[0][0]};"),
                         [[admin[0][0], str(requested)]])
        self.assertEqual(sorted(row[0] for row in run_sql(
            f"SELECT sub_type FROM system_operate_log WHERE tenant_id = {requested};")), ["创建用户", "创建角色"])

        # 同一编号再建：租户主键冲突，事务回滚，新管理员账号与角色都不留下
        again = self.tenant_body(package_requested, id=requested)
        self.assertEqual(self.call("POST", "/system/tenant/create", again), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(again['username'])};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE tenant_id = {requested};"), 1)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(again['name'])};"), 0)
        # id 为 0：自增
        generated = self.call("POST", "/system/tenant/create", self.tenant_body(package_requested, id=0))["data"]
        self.assertNotIn(generated, (0, requested))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE tenant_id = {generated};"), 1)

    def test_tenant_with_id_but_no_account(self):
        # TenantSaveReqVO 唯一的账号校验 @AssertTrue isUsernameValid（同时检查 username、password）：id 非 null 时恒真，
        # 创建请求不带账号也能过校验；随后建管理员
        # 账号失败（Java：BCrypt 编码 null 密码抛异常），系统异常，整个事务回滚
        package_id = self.package([])
        requested = free_id("system_tenant")
        body = {k: v for k, v in self.tenant_body(package_id, id=requested).items() if k not in ("username", "password")}
        self.assertEqual(self.call("POST", "/system/tenant/create", body), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE id = {requested} "
                               f"OR name = {sql_string(body['name'])};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE tenant_id = {requested};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE tenant_id = {requested};"), 0)

    def package_create(self, menu_ids, package_id):
        return self.call("POST", "/system/tenant-package/create",
                         {"id": package_id, "name": "e2e php 编号套餐 " + tag(), "status": 0, "menuIds": menu_ids})


class TenantHistoryTest(Base):
    """库里已有的历史数据：套餐菜单含 null、同名的租户或套餐、域名列表含 null。"""

    def history_package(self, menu_ids_json, name=None):
        name = name or "e2e php 历史套餐 " + tag()
        rows = run_sql("INSERT INTO system_tenant_package (name, status, remark, menu_ids) "
                       f"VALUES ({sql_string(name)}, 0, '', {sql_string(menu_ids_json)}); SELECT LAST_INSERT_ID();")
        return int(rows[-1][0])

    def admin_role_menus(self, tenant_id):
        role = run_sql(f"SELECT id FROM system_role WHERE tenant_id = {tenant_id} AND code = 'tenant_admin';")[0][0]
        return role, sorted(int(row[0]) for row in run_sql(
            f"SELECT menu_id FROM system_role_menu WHERE role_id = {role} AND deleted = b'0';"))

    def test_null_menu_member(self):
        m1, m2 = self.menu("历史菜单一" + tag()), self.menu("历史菜单二" + tag())
        with_null = self.history_package(f"[{m1},null,{m2}]")
        # 详情、分页照读 null 成员（HashSet：null 落在 0 号桶）
        got = self.call("GET", "/system/tenant-package/get", id=with_null)["data"]["menuIds"]
        self.assertEqual(got, hash_set_order([m1, None, m2]))
        name = run_sql(f"SELECT name FROM system_tenant_package WHERE id = {with_null};")[0][0]
        page = self.call("GET", "/system/tenant-package/page", pageNo=1, pageSize=10, name=name)["data"]
        self.assertEqual([item["menuIds"] for item in page["list"]], [got])

        # 用它建租户：写租户管理员角色菜单失败，整个事务回滚
        body = self.tenant_body(with_null)
        self.assertEqual(self.call("POST", "/system/tenant/create", body), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(body['name'])};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(body['username'])};"), 0)

        # 已有租户改到这个套餐：同样失败回滚，套餐与角色菜单不变
        clean = self.package([m1, m2])
        tenant_body = self.tenant_body(clean)
        tenant = self.call("POST", "/system/tenant/create", tenant_body)["data"]
        role, menus = self.admin_role_menus(tenant)
        self.assertEqual(menus, sorted([m1, m2]))
        update = {k: v for k, v in tenant_body.items() if k not in ("username", "password")}
        self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": tenant, "packageId": with_null}),
                         SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT package_id FROM system_tenant WHERE id = {tenant};"), [[str(clean)]])

        # 历史租户挂在含 null 的套餐上，改套餐菜单为同样的非 null 成员：isEqualList 因 null 不相等，照常传播
        run_sql(f"UPDATE system_tenant SET package_id = {with_null} WHERE id = {tenant}; "
                f"UPDATE system_role_menu SET deleted = b'1' WHERE role_id = {role} AND menu_id = {m2};")
        self.assertEqual(self.admin_role_menus(tenant)[1], [m1])
        self.assertEqual(self.call("PUT", "/system/tenant-package/update",
                                   {"id": with_null, "name": name, "status": 0, "menuIds": [m1, m2]}), ok(True))
        self.assertEqual(self.admin_role_menus(tenant)[1], sorted([m1, m2]))
        self.assertEqual(run_sql(f"SELECT menu_ids FROM system_tenant_package WHERE id = {with_null};")[0][0].count("null"), 0)

    def test_duplicate_names(self):
        name = "e2e php 重名套餐 " + self.suffix
        self.history_package("[]", name)
        self.history_package("[]", name)
        # selectOne 多行：系统异常，而不是「已经存在该名字的租户套餐」
        self.assertEqual(self.call("POST", "/system/tenant-package/create", {"name": name, "status": 0, "menuIds": []}),
                         SYSTEM_ERROR)
        other = self.package([])
        self.assertEqual(self.call("PUT", "/system/tenant-package/update",
                                   {"id": other, "name": name, "status": 0, "menuIds": []}), SYSTEM_ERROR)
        # 单行同名仍是业务错误
        single = "e2e php 单个套餐 " + self.suffix
        self.history_package("[]", single)
        self.assertEqual(self.call("POST", "/system/tenant-package/create", {"name": single, "status": 0, "menuIds": []}),
                         error(1002016003, "已经存在该名字的租户套餐"))

        tenant_name = "e2e-php-dup-" + self.suffix
        create_tenant(tenant_name)
        create_tenant(tenant_name)
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(other, name=tenant_name)), SYSTEM_ERROR)
        single_tenant = "e2e-php-one-" + self.suffix
        create_tenant(single_tenant)
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(other, name=single_tenant)),
                         error(1002015004, f"名字为【{single_tenant}】的租户已存在"))

    def test_websites_null_member(self):
        package_id = self.package([])
        site = f"n-{self.suffix}.example"
        first = self.call("POST", "/system/tenant/create", self.tenant_body(package_id, websites=[None, site]))["data"]
        # CollUtil.join：null 写成文本 null；读回时 null 是普通的一段
        self.assertEqual(run_sql(f"SELECT websites FROM system_tenant WHERE id = {first};"), [[f"null,{site}"]])
        self.assertEqual(self.call("GET", "/system/tenant/get", id=first)["data"]["websites"], ["null", site])
        # null 成员不参与查重（FIND_IN_SET(NULL, …) 查不到行）；文本 "null" 照常查重
        second = self.call("POST", "/system/tenant/create", self.tenant_body(package_id, websites=[None]))
        self.assertEqual(second["code"], 0, second)
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(package_id, websites=["null"])),
                         error(1002015005, "域名为【null】的租户已存在"))


class UserRelationBoundaryTest(Base):
    """Java 同源边界：AdminUserServiceImpl#updateUser 的校验关闭数据权限，updateById 受数据权限过滤，updateUserPost 不受。
    范围外的用户主行不变，但岗位关联照请求改变、日志照写。这里记录真实行为，不声称关联已隔离。"""

    def test_out_of_scope_update_changes_posts_not_row(self):
        other = create_tenant("e2e-php-rel-" + self.suffix)
        dept_a, dept_b = create_dept(other, "A" + self.suffix), create_dept(other, "B" + self.suffix)
        viewer, _, username, password = granted_user(other, ["system:user:update"], data_scope=3)
        run_sql(f"UPDATE system_users SET dept_id = {dept_a} WHERE id = {viewer};")
        target = create_user(other, "e2erel" + self.suffix, "pass1234")
        run_sql(f"UPDATE system_users SET dept_id = {dept_b} WHERE id = {target};")
        post = int(run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) "
                           f"VALUES ('rel{self.suffix}', '关联岗{self.suffix}', 0, 0, {other}); SELECT LAST_INSERT_ID();")[-1][0])
        token = login_token(other, username, password)

        updated = api("PUT", "/system/user/update", {"id": int(target), "username": "e2erel" + self.suffix,
                                                     "nickname": "范围外改名", "postIds": [post]},
                      token=token, tenant_id=other)
        self.assertEqual(updated, ok(True))
        # 主行受数据权限过滤：昵称、post_ids 都没变
        self.assertEqual(run_sql(f"SELECT nickname, post_ids FROM system_users WHERE id = {target};"),
                         [["e2erel" + self.suffix, "NULL"]])
        # 关联表不受数据权限过滤：岗位关联已写入
        self.assertEqual(run_sql(f"SELECT post_id, tenant_id FROM system_user_post WHERE user_id = {target} "
                                 "AND deleted = b'0';"), [[str(post), str(other)]])
        self.assertEqual(count("SELECT COUNT(*) FROM system_operate_log WHERE type = 'SYSTEM 用户' "
                               f"AND sub_type = '更新用户' AND biz_id = {target};"), 1)


class BindingTest(Base):
    """请求绑定：过期时间、`name[]` 回退、日期数组的每一项。"""

    def test_expire_time(self):
        package_id = self.package([])
        body = self.tenant_body(package_id)
        tenant = self.call("POST", "/system/tenant/create", body)["data"]
        update = {k: v for k, v in body.items() if k not in ("username", "password")}
        # 带偏移的换成服务时区的墙上时间（按 server_wall 计算，不假定 +08:00）；不带偏移的原样
        cases = (
            ("2099-01-01T10:20", "2099-01-01 10:20:00"),
            ("2099-01-01T10:20+08:00", server_wall(2099, 1, 1, 2, 20)),
            ("2099-01-01T02:20Z", server_wall(2099, 1, 1, 2, 20)),
            # MySQL datetime 舍入到秒；PostgreSQL timestamp 存到微秒，超过微秒按微秒四舍五入
            # （同 pgjdbc，固定 Java 实测 .123456789 存 .123457，见 test_php_datetime_precision）
            ("2099-01-01T10:20:30.123456789+08:00",
             server_wall(2099, 1, 1, 2, 20, 30) + (".123457" if is_postgres() else "")),
            ("2099-01-01T02:20:30.5Z", server_wall(2099, 1, 1, 2, 20, 30) + ".5" if is_postgres()
             else server_wall(2099, 1, 1, 2, 20, 31)),
            ("2099-01-01T07:50:30+05:30[Asia/Kolkata]", server_wall(2099, 1, 1, 2, 20, 30)),
            # JDK 25 实测：进入 ISO 分支后偏移 Z 不区分大小写
            ("2099-01-01T02:20:30z", server_wall(2099, 1, 1, 2, 20, 30)),
            # 区域名的大写 T 让文本进 ISO 分支（Java text.contains("T")），分隔符可以是小写 t（评审 N2-01）
            ("2099-01-01t11:20:30+09:00[Asia/Tokyo]", server_wall(2099, 1, 1, 2, 20, 30)),
        )
        for text, stored in cases:
            with self.subTest(text=text):
                self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": tenant, "expireTime": text}),
                                 ok(True))
                self.assertEqual(run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant};"), [[stored]])
        # 纯 Unicode 空白：StrUtil.isBlank 读成 null，@NotNull 报 400
        for blank in ("\u3000", " \t", "\ufeff", "\u00a0\u3164"):
            with self.subTest(blank=blank.encode("unicode_escape")):
                self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": tenant, "expireTime": blank}),
                                 invalid("过期时间不能为空"))
        # ISO_DATE_TIME 不认的写法（偏移格式不对；区域名区分大小写）：反序列化失败，系统异常。
        # 只有小写 t 的文本不进 ISO 分支，走 Hutool DateUtil.parse 抛 DateException，同样是系统异常（评审 N2-01 探针）
        for bad in ("2099-01-01T10:20+08", "2099-01-01T10:20+0800", "2099-01-01T02:20:30z[utc]",
                    "2099-01-01t02:20:30", "2099-01-01t02:20:30z", "2099-01-01t02:20"):
            with self.subTest(bad=bad):
                self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": tenant, "expireTime": bad}),
                                 SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT expire_time FROM system_tenant WHERE id = {tenant};"),
                         [[server_wall(2099, 1, 1, 2, 20, 30)]])

    def test_query_time_iso_fallback(self):
        # b699167 独立验收 P3：查询参数 LocalDateTime 先按 yyyy-MM-dd HH:mm:ss，失败后 Spring 回退 LocalDateTime.parse
        # （T 不区分大小写、0~9 位小数、可带结尾的点；JDK 实跑）。参数配置分页断言过滤结果，登录日志分页（独立验收的
        # 复现接口）断言接受
        key = "e2e.php.qtime." + self.suffix
        created = self.call("POST", "/infra/config/create", {"category": "e2e", "name": "时间" + self.suffix, "key": key,
                                                             "value": "v", "visible": True})
        self.assertEqual(created["code"], 0, created)
        for low, high in (("2000-01-01t00:00:00", "2999-12-31t23:59:59"),
                          ("2000-01-01T00:00:00.1234567", "2999-12-31T23:59:59.123456789"),
                          ("2000-01-01T00:00:00.", "2999-12-31T23:59")):
            with self.subTest(low=low, high=high):
                page = self.call("GET", "/infra/config/page", pageNo=1, pageSize=10, key=key, createTime=[low, high])
                self.assertEqual([item["id"] for item in page["data"]["list"]], [created["data"]], page)
                login_page = self.call("GET", "/system/login-log/page", pageNo=1, pageSize=1, createTime=[low, high])
                self.assertEqual(login_page["code"], 0, login_page)
        for bad in ("2000-01-01T00", "2000-01-01T00:00:00Z", "2000-01-01T00:00:00.1234567890"):
            with self.subTest(bad=bad):
                self.assertEqual(self.call("GET", "/infra/config/page", pageNo=1, pageSize=10, key=key,
                                           createTime=[bad, "2999-12-31 00:00:00"])["code"], 400)

    def test_config_key_bracket_fallback(self):
        key = "e2e.php.fix." + self.suffix
        created = self.call("POST", "/infra/config/create", {"category": "e2e", "name": "修订" + self.suffix, "key": key,
                                                             "value": "v-" + self.suffix, "visible": True})
        self.assertEqual(created["code"], 0, created)
        path = "/infra/config/get-value-by-key"
        self.assertEqual(api("GET", path, tenant_id=self.tenant_id, query={"key[]": key}), ok("v-" + self.suffix))
        # key 与 key[] 同时出现：只用 key
        self.assertEqual(api("GET", path, tenant_id=self.tenant_id, query={"key": key, "key[]": "nope." + self.suffix}),
                         ok("v-" + self.suffix))
        self.assertEqual(api("GET", path, tenant_id=self.tenant_id, query={"key": "nope." + self.suffix, "key[]": key}),
                         ok(None))
        self.assertEqual(api("GET", path, tenant_id=self.tenant_id, query={"key[0]": key}), error(400, "请求参数缺失:key"))

    def test_date_array_every_element(self):
        # 先在本租户留一条操作日志，保证每个分页在宽区间内都有数据
        self.assertEqual(self.call("POST", "/system/role/create", {"name": "日期角色" + self.suffix,
                                                                   "code": "date_" + self.suffix, "sort": 1,
                                                                   "status": 0})["code"], 0)
        pages = ("/infra/config/page", "/system/dict-type/page", "/system/role/page", "/system/operate-log/page",
                 "/system/tenant/page", "/system/tenant-package/page")
        valid = ["2000-01-01 00:00:00", "2100-01-01 00:00:00"]
        for path in pages:
            with self.subTest(path=path):
                good = api("GET", path, tenant_id=self.tenant_id,
                           query={"pageNo": 1, "pageSize": 1, "createTime": valid + ["2100-01-02 00:00:00"]})
                self.assertEqual(good["code"], 0, good)
                self.assertGreaterEqual(good["data"]["total"], 1)
                for query in ({"createTime": valid + ["bad"]},
                              {"createTime": ",".join(valid + ["bad"])},
                              {"createTime[0]": valid[0], "createTime[1]": valid[1], "createTime[2]": "bad"}):
                    bad = api("GET", path, tenant_id=self.tenant_id, query={"pageNo": 1, "pageSize": 1, **query})
                    self.assertEqual(bad["code"], 400, bad)
                    self.assertTrue(bad["msg"].endswith("for value [bad]"), bad)
                # 第三项有效时，过滤只用前两项：区间之外的第三项不影响结果
                narrow = api("GET", path, tenant_id=self.tenant_id,
                             query={"pageNo": 1, "pageSize": 1,
                                    "createTime": ["1990-01-01 00:00:00", "1990-01-02 00:00:00", "2100-01-01 00:00:00"]})
                self.assertEqual((narrow["code"], narrow["data"]["total"]), (0, 0), narrow)


@unittest.skipUnless(SSE_ENABLED, "服务没有开启 SSE（--server-env YUDAO_SSE_ENABLE=true）")
class SseBracketParamTest(Base):
    """SseController 的 clientId、connectionId 都是 @RequestParam：没有值时回退 `name[]`（WebSocket 握手的 clientId 是
    ServletRequest#getParameter，不回退，由 test_infra_websocket 覆盖普通写法）。"""

    def test_close_and_connect_bracket(self):
        tenant = create_tenant("e2e-php-sse-" + self.suffix)
        _, token = new_admin(tenant)

        def close(query):
            return request("POST", "/infra/sse/close?" + urllib.parse.urlencode(query), headers=bearer(token, tenant))

        self.assertEqual(close({"connectionId[]": "sse:none"}), ok(False))
        self.assertEqual(close({"connectionId[0]": "sse:none"}), error(400, "请求参数缺失:connectionId"))

        # clientId[] 与 clientId 是同一个客户端：后连的替换先连的
        first = Stream(token, {"clientId[]": "e2e-bracket"})
        connected_id(self, first)
        second = Stream(token, {"clientId": "e2e-bracket"})
        second_id = connected_id(self, second)
        self.assertEqual(first.next(), "event:close\ndata:" + compact({
            "reason": "REPLACED", "reconnect": False, "message": "同一客户端重新连接，旧连接被替换"}) + "\n\n")
        first.expect_end(self)

        # connectionId[] 关闭自己的连接
        self.assertEqual(close({"connectionId[]": second_id}), ok(True))
        self.assertEqual(second.next(), "event:close\ndata:" + compact({
            "reason": "CLIENT_CLOSE", "reconnect": False, "message": "客户端主动关闭"}) + "\n\n")
        second.expect_end(self)


if __name__ == "__main__":
    unittest.main()
