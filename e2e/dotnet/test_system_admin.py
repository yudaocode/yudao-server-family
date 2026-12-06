"""System 管理端的 HTTP E2E（主实例）：部门、岗位、字典、菜单的增删改查，两个租户隔离，权限码与参数校验的先后，
部门的五种数据范围，租户套餐限制菜单，以及查询参数的位置、集合与转换文案。角色、用户、租户管理接线后在本文件续写。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- DeptServiceImpl（父部门、环、同级重名、validateDeptListDataScope）、PostServiceImpl、DictTypeServiceImpl
  （deleted_time、updateToDelete、selectByIds 空集合）、DictDataServiceImpl
- PermissionServiceImpl#getDeptDataPermission、DeptDataPermissionRule（部门表按 id，都不满足时 null = null）
- ErrorCodeConstants 的业务码与文案；Spring MVC 在 @PreAuthorize 之前完成参数绑定与 @Valid 校验；
  @RequestParam 的 StringToCollectionConverter 与 MethodArgumentTypeMismatchException 文案（Spring 6.2）
与 e2e/go/test_system_admin.py 同名用例的断言相同（共用用例待协调方抽到仓库根 e2e/）。
"""

import secrets
import unittest
import urllib.parse

from e2e_support import (create_admin, create_menu, create_role, create_tenant, create_user, grant_menu, grant_role,
                         hold_sql, request, root_admin, run_sql, sql_string)
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, login, tenant_headers

FORBIDDEN = {"code": 403, "msg": "没有该操作权限", "data": None}
SYSTEM_ERROR = {"code": 500, "msg": "系统异常", "data": None}


def tag():
    return secrets.token_hex(3)


def ok(data):
    return {"code": 0, "msg": "", "data": data}


def error(code, msg):
    return {"code": code, "msg": msg, "data": None}


def invalid(msg):
    return error(400, "请求参数不正确:" + msg)


_ROOT_TOKEN = None


def root_token():
    global _ROOT_TOKEN
    if _ROOT_TOKEN is None:
        body = login()
        assert body["code"] == 0, body
        _ROOT_TOKEN = body["data"]["accessToken"]
    return _ROOT_TOKEN


def api(method, path, body=None, token=None, tenant_id=None, query=None):
    """以根管理员（或指定令牌）调用管理接口。"""
    if query:
        path += "?" + urllib.parse.urlencode(query, doseq=True)
    return request(method, "/admin-api" + path, headers=bearer(token or root_token(), tenant_id), body=body)


def login_token(tenant_id, username, password):
    body = login(username, password, headers=tenant_headers(tenant_id))
    assert body["code"] == 0, body
    return body["data"]["accessToken"]


def create_dept(tenant_id, name, parent_id=0, status=0):
    return run_sql("INSERT INTO system_dept (name, parent_id, sort, status, tenant_id) VALUES "
                   f"({sql_string(name)}, {parent_id}, 0, {status}, {tenant_id}); SELECT LAST_INSERT_ID();")[-1][0]


def set_dept(user_id, dept_id):
    run_sql(f"UPDATE system_users SET dept_id = {dept_id} WHERE id = {user_id};")


def granted_user(tenant_id, permissions, data_scope=1):
    """在租户下建一个普通用户，给它一个拥有指定权限的普通角色，返回 (用户编号, 角色编号, 用户名, 密码)。"""
    suffix = tag()
    username, password = "e2eu" + suffix, "pass1234"
    user_id = create_user(tenant_id, username, password)
    role_id = create_role(tenant_id, "e2e_role_" + suffix)
    run_sql(f"UPDATE system_role SET data_scope = {data_scope} WHERE id = {role_id};")
    grant_role(user_id, role_id, tenant_id)
    for permission in permissions:
        grant_menu(role_id, create_menu(f"e2e {permission} {suffix}", permission, menu_type=3), tenant_id)
    return user_id, role_id, username, password


def count(sql):
    return int(run_sql(sql)[0][0])


class PermissionAndValidationTest(unittest.TestCase):
    maxDiff = None

    def test_validation_before_permission_and_two_tenants(self):
        tenant_a, tenant_b = create_tenant("e2e-admin-a-" + tag()), create_tenant("e2e-admin-b-" + tag())
        _, _, username, password = granted_user(tenant_a, ["system:post:query"])
        token = login_token(tenant_a, username, password)
        post = {"name": "e2e" + tag(), "code": "e2e_" + tag(), "sort": 1, "status": 5}
        # 没有 system:post:create：参数校验失败先返回 400，参数合法才轮到 403
        self.assertEqual(api("POST", "/system/post/create", post, token, tenant_a), invalid("必须在指定范围 [0, 1]"))
        self.assertEqual(api("POST", "/system/post/create", {**post, "status": 0}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/dept/list", token=token, tenant_id=tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/dict-type/page", token=token, tenant_id=tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10})["code"], 0)
        # 只需登录的接口
        for path in ("/system/dept/simple-list", "/system/post/simple-list", "/system/dict-type/simple-list",
                     "/system/dict-data/simple-list"):
            with self.subTest(path=path):
                self.assertEqual(api("GET", path, token=token, tenant_id=tenant_a)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/system/post/simple-list", headers=tenant_headers(tenant_a)),
                         UNAUTHORIZED)

        # 两个租户的数据互不可见；令牌不能访问别的租户
        post_b = run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES "
                         f"('b{tag()}', 'b{tag()}', 0, 0, {tenant_b}); SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 100})["data"]["list"], [])
        self.assertEqual(api("GET", "/system/post/get", query={"id": post_b}, tenant_id=root_admin()["tenant_id"]),
                         ok(None))
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_b,
                             query={"pageNo": 1, "pageSize": 10}), error(403, "您无权访问该租户的数据"))

    def test_single_field_validation(self):
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(api("GET", "/system/post/page", query={"pageNo": 1, "pageSize": 0}, tenant_id=root_tenant),
                         invalid("每页条数最小值为 1"))
        self.assertEqual(api("GET", "/system/post/page", query={"pageSize": 201}, tenant_id=root_tenant),
                         invalid("每页条数最大值为 200"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": " ", "sort": 1, "status": 0},
                             tenant_id=root_tenant), invalid("部门名称不能为空"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": "d" + tag(), "sort": 1, "status": 0,
                                                             "email": "x"}, tenant_id=root_tenant),
                         invalid("邮箱格式不正确"))
        self.assertEqual(api("POST", "/system/dict-type/create", {"name": "n", "status": 0}, tenant_id=root_tenant),
                         invalid("字典类型不能为空"))


class DataScopeTest(unittest.TestCase):
    maxDiff = None

    def test_five_data_scopes(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-scope-" + suffix)
        dept_a = create_dept(tenant_id, "A" + suffix)
        dept_a1 = create_dept(tenant_id, "A1" + suffix, parent_id=dept_a)
        dept_b = create_dept(tenant_id, "B" + suffix)
        viewer, role_id, username, password = granted_user(tenant_id, ["system:dept:query", "system:dept:delete"])
        set_dept(viewer, dept_a)
        token = login_token(tenant_id, username, password)

        def visible():
            depts = api("GET", "/system/dept/list", token=token, tenant_id=tenant_id)
            self.assertEqual(depts["code"], 0, depts)
            return sorted(item["id"] for item in depts["data"])

        ids = lambda *values: sorted(int(value) for value in values)  # noqa: E731
        cases = (
            (1, "", ids(dept_a, dept_a1, dept_b)),
            # 自定义部门同时包含自己所在部门
            (2, f"[{dept_b}]", ids(dept_a, dept_b)),
            (3, "", ids(dept_a)),
            (4, "", ids(dept_a, dept_a1)),
            # 仅本人：部门表没有用户列，看不到任何部门
            (5, "", []),
        )
        for scope, dept_ids, depts in cases:
            with self.subTest(scope=scope):
                # 数据权限不缓存，改库立即生效
                run_sql(f"UPDATE system_role SET data_scope = {scope}, data_scope_dept_ids = {sql_string(dept_ids)} "
                        f"WHERE id = {role_id};")
                self.assertEqual(visible(), depts)

        # 范围外的部门读不到；批量删除先校验每个部门都在数据范围内，避免「部分成功」
        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        self.assertEqual(api("GET", "/system/dept/get", token=token, tenant_id=tenant_id, query={"id": dept_b}),
                         ok(None))
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_dept WHERE id = {dept_b};"), [["0"]])


class CrudTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, **query):
        return api(method, path, body, tenant_id=self.tenant_id, query=query or None)

    def test_dept(self):
        parent = self.call("POST", "/system/dept/create", {"name": "父" + self.suffix, "sort": 1, "status": 0})["data"]
        child = self.call("POST", "/system/dept/create",
                          {"name": "子" + self.suffix, "parentId": parent, "sort": 1, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/dept/create",
                                   {"name": "子" + self.suffix, "parentId": parent, "sort": 2, "status": 0}),
                         error(1002004000, "已经存在该名字的部门"))
        self.assertEqual(self.call("PUT", "/system/dept/update",
                                   {"id": parent, "name": "父" + self.suffix, "parentId": parent, "sort": 1,
                                    "status": 0}), error(1002004004, "不能设置自己为父部门"))
        self.assertEqual(self.call("PUT", "/system/dept/update",
                                   {"id": parent, "name": "父" + self.suffix, "parentId": child, "sort": 1,
                                    "status": 0}), error(1002004007, "不能设置自己的子部门为父部门"))
        self.assertEqual(self.call("DELETE", "/system/dept/delete", id=parent),
                         error(1002004003, "存在子部门，无法删除"))
        got = self.call("GET", "/system/dept/get", id=child)["data"]
        self.assertEqual((got["id"], got["parentId"], got["name"]), (child, parent, "子" + self.suffix))
        self.assertEqual(self.call("DELETE", "/system/dept/delete", id=child), ok(True))
        self.assertEqual(self.call("DELETE", "/system/dept/delete", id=parent), ok(True))
        self.assertEqual(self.call("GET", "/system/dept/get", id=parent), ok(None))

    def test_post(self):
        body = {"name": "岗位" + self.suffix, "code": "post_" + self.suffix, "sort": 1, "status": 0}
        post_id = self.call("POST", "/system/post/create", body)["data"]
        self.assertEqual(self.call("POST", "/system/post/create", {**body, "code": "x" + self.suffix}),
                         error(1002005002, "已经存在该名字的岗位"))
        self.assertEqual(self.call("POST", "/system/post/create", {**body, "name": "x" + self.suffix}),
                         error(1002005003, "已经存在该标识的岗位"))
        page = self.call("GET", "/system/post/page", pageNo=1, pageSize=10, code="post_" + self.suffix)["data"]
        self.assertEqual((page["total"], page["list"][0]["id"]), (1, post_id))
        self.assertEqual(self.call("PUT", "/system/post/update", {**body, "id": post_id, "remark": "备注"}), ok(True))
        self.assertEqual(self.call("GET", "/system/post/get", id=post_id)["data"]["remark"], "备注")
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=post_id), ok(True))
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=post_id), error(1002005000, "当前岗位不存在"))

    def test_dict(self):
        dict_type = "e2e_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "字典" + self.suffix, "type": dict_type, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "另一个" + self.suffix, "type": dict_type, "status": 0}),
                         error(1002006004, "已经存在该类型的字典类型"))
        data_id = self.call("POST", "/system/dict-data/create",
                            {"sort": 1, "label": "甲", "value": "a", "dictType": dict_type, "status": 0})["data"]
        simple = self.call("GET", "/system/dict-data/simple-list")["data"]
        # 插入时跳过 null 字段，color_type、css_class 取库默认值空串
        self.assertIn({"dictType": dict_type, "value": "a", "label": "甲", "colorType": "", "cssClass": ""}, simple)
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete", id=type_id),
                         error(1002006005, "无法删除，该字典类型还有字典数据"))
        self.assertEqual(self.call("DELETE", "/system/dict-data/delete", id=data_id), ok(True))
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete", id=type_id), ok(True))
        # 删除后同名类型可以再建（删除时写入 deleted_time）
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "字典" + self.suffix, "type": dict_type, "status": 0})["code"], 0)


class MenuTest(unittest.TestCase):
    """菜单：父菜单与重名校验、按钮属性置空、删除清理当前租户的角色授权、租户套餐限制菜单列表。
    断言来源：MenuServiceImpl、PermissionServiceImpl#processMenuDeleted（RoleMenuMapper 经租户插件只删当前租户）、
    TenantServiceImpl#handleTenantMenu。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, "/system/menu" + path, body, token=token, tenant_id=tenant_id or self.tenant_id,
                   query=query or None)

    def test_menu_crud_rules(self):
        base = {"type": 1, "sort": 1, "parentId": 0, "path": "/e2e-" + self.suffix, "status": 0}
        parent = self.call("POST", "/create", {**base, "name": "目录" + self.suffix})["data"]
        self.assertEqual(self.call("POST", "/create", {**base, "name": "目录" + self.suffix}),
                         error(1002001000, "已经存在该名字的菜单"))
        button = self.call("POST", "/create", {"name": "按钮" + self.suffix, "permission": f"e2e:{self.suffix}:btn",
                                               "type": 3, "sort": 2, "parentId": parent, "status": 0, "path": "/x",
                                               "icon": "i", "component": "c", "componentName": "n"})["data"]
        got = self.call("GET", "/get", id=button)["data"]
        # 按钮的组件、组件名、图标、路由地址置空串；未传的布尔列取库默认值 b'1'
        self.assertEqual({k: got[k] for k in ("path", "icon", "component", "componentName", "visible", "keepAlive",
                                              "alwaysShow", "permission", "parentId")},
                         {"path": "", "icon": "", "component": "", "componentName": "", "visible": True,
                          "keepAlive": True, "alwaysShow": True, "permission": f"e2e:{self.suffix}:btn",
                          "parentId": parent})
        self.assertEqual(self.call("POST", "/create", {**base, "name": "子" + self.suffix, "parentId": button}),
                         error(1002001005, "父菜单的类型必须是目录或者菜单"))
        self.assertEqual(self.call("POST", "/create", {**base, "name": "子" + self.suffix, "parentId": 999_999_999}),
                         error(1002001001, "父菜单不存在"))
        self.assertEqual(self.call("PUT", "/update", {**base, "id": parent, "name": "目录" + self.suffix,
                                                      "parentId": parent}), error(1002001002, "不能设置自己为父菜单"))
        self.assertEqual(self.call("PUT", "/update", {**base, "name": "无编号" + self.suffix}),
                         error(1002001003, "菜单不存在"))
        component = "E2e" + self.suffix
        self.call("POST", "/create", {**base, "name": "组件" + self.suffix, "type": 2, "componentName": component})
        self.assertEqual(self.call("POST", "/create", {**base, "name": "组件 2 " + self.suffix, "type": 2,
                                                       "componentName": component}),
                         error(1002001006, "已经存在该组件名的菜单"))
        # 更新只写非 null 的字段：remark 之类没传的列不动
        self.assertEqual(self.call("PUT", "/update", {**base, "id": parent, "name": "目录改" + self.suffix,
                                                      "visible": False}), ok(True))
        got = self.call("GET", "/get", id=parent)["data"]
        self.assertEqual((got["name"], got["visible"], got["keepAlive"]), ("目录改" + self.suffix, False, True))
        self.assertEqual(self.call("DELETE", "/delete", id=parent), error(1002001004, "存在子菜单，无法删除"))
        self.assertEqual(self.call("DELETE", "/delete", id=999_999_999), error(1002001003, "菜单不存在"))

        # 删除菜单只清理当前租户的角色授权
        other = create_tenant("e2e-menu-" + tag())
        own_role = create_role(self.tenant_id, "e2e_menu_" + self.suffix)
        other_role = create_role(other, "e2e_menu_" + self.suffix)
        grant_menu(own_role, button, self.tenant_id)
        grant_menu(other_role, button, other)
        self.assertEqual(self.call("DELETE", "/delete", id=button), ok(True))
        self.assertEqual(self.call("GET", "/get", id=button), ok(None))
        self.assertEqual(run_sql(f"SELECT tenant_id, deleted + 0 FROM system_role_menu WHERE menu_id = {button} "
                                 "ORDER BY tenant_id;"),
                         sorted([[str(self.tenant_id), "1"], [str(other), "0"]], key=lambda row: int(row[0])))

    def test_list_filters_and_null_members(self):
        enabled = create_menu("e2e 列表 " + self.suffix, f"e2e:{self.suffix}:a", menu_type=1)
        disabled = create_menu("e2e 列表停用 " + self.suffix, f"e2e:{self.suffix}:b", menu_type=1, status=1)
        child_of_disabled = create_menu("e2e 列表子 " + self.suffix, f"e2e:{self.suffix}:c", menu_type=2,
                                        parent_id=disabled)
        listed = [item["id"] for item in self.call("GET", "/list", name="列表")["data"]
                  if item["name"].endswith(self.suffix)]
        self.assertEqual(sorted(listed), sorted(int(value) for value in (enabled, disabled, child_of_disabled)))
        self.assertEqual([item["id"] for item in self.call("GET", "/list", name="列表", status=1)["data"]
                          if item["name"].endswith(self.suffix)], [int(disabled)])
        # 精简列表：只要开启的，父链上有禁用的也去掉
        simple = [item["id"] for item in self.call("GET", "/simple-list")["data"]]
        self.assertIn(int(enabled), simple)
        self.assertNotIn(int(disabled), simple)
        self.assertNotIn(int(child_of_disabled), simple)
        # 批量删除含 null：Java 清理缓存时键为 null，整体回滚
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{enabled},"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_menu WHERE id = {enabled} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{disabled}"),
                         error(1002001004, "存在子菜单，无法删除"))
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{enabled},{child_of_disabled}"), ok(True))
        self.assertEqual(self.call("DELETE", "/delete-list", ids=""), ok(True))

    def test_tenant_package_limits_menu_list(self):
        inside = create_menu("e2e 套餐内 " + self.suffix, f"e2e:{self.suffix}:in", menu_type=1)
        outside = create_menu("e2e 套餐外 " + self.suffix, f"e2e:{self.suffix}:out", menu_type=1)
        package_id = run_sql("INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES "
                             f"('e2e 套餐 {self.suffix}', 0, '', '[{inside}]'); SELECT LAST_INSERT_ID();")[-1][0]
        tenant_id = run_sql("INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, "
                            f"account_count) VALUES ('e2e-pkg-{self.suffix}', 'e2e', 0, '', {package_id}, "
                            "'2099-01-01 00:00:00', 100); SELECT LAST_INSERT_ID();")[-1][0]
        _, _, username, password = granted_user(tenant_id, ["system:menu:query"])
        token = login_token(tenant_id, username, password)

        def names(found_token):
            data = self.call("GET", "/list", token=found_token, tenant_id=tenant_id, name=self.suffix)["data"]
            return sorted(item["id"] for item in data)

        self.assertEqual(names(token), [int(inside)])
        # 超级管理员不受租户套餐限制
        admin_name, admin_password = "e2epkg" + self.suffix, "Pw" + tag()
        create_admin(tenant_id, admin_name, admin_password)
        self.assertEqual(names(login_token(tenant_id, admin_name, admin_password)), sorted([int(inside), int(outside)]))

        # 跨租户访问：超管角色在登录租户判定（MenuServiceImpl#getMenuListByTenant），根租户超管访问套餐租户仍看到全部菜单；
        # 根租户里只有 system:tenant:visit 的普通用户访问时，按被访问租户的套餐过滤（跨租户时不校验权限码，skipPermissionCheck）
        home = root_admin()["tenant_id"]

        def visit_names(found_token):
            headers = {**bearer(found_token, home), "visit-tenant-id": str(tenant_id)}
            body = request("GET", "/admin-api/system/menu/list?" + urllib.parse.urlencode({"name": self.suffix}),
                           headers=headers)
            self.assertEqual(body["code"], 0, body)
            return sorted(item["id"] for item in body["data"])

        self.assertEqual(visit_names(root_token()), sorted([int(inside), int(outside)]))
        _, _, visitor, visitor_password = granted_user(home, ["system:tenant:visit"])
        self.assertEqual(visit_names(login_token(home, visitor, visitor_password)), [int(inside)])


class TwoTenantTest(unittest.TestCase):
    """部门、岗位按租户隔离：另一个租户的数据在当前租户读不到、改不到，唯一性校验也只在租户内。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.other = create_tenant("e2e-two-" + tag())
        self.suffix = tag()

    def call(self, method, path, body=None, **query):
        return api(method, path, body, tenant_id=self.tenant_id, query=query or None)

    def test_dept(self):
        name = "跨租户部门" + self.suffix
        foreign = create_dept(self.other, name)
        self.assertEqual(self.call("GET", "/system/dept/get", id=foreign), ok(None))
        self.assertEqual(self.call("GET", "/system/dept/list", name=name), ok([]))
        self.assertEqual(self.call("PUT", "/system/dept/update", {"id": foreign, "name": "改", "sort": 1, "status": 0}),
                         error(1002004002, "当前部门不存在"))
        self.assertEqual(self.call("DELETE", "/system/dept/delete", id=foreign), error(1002004002, "当前部门不存在"))
        # 同名部门只在本租户内判重
        own = self.call("POST", "/system/dept/create", {"name": name, "sort": 1, "status": 0})
        self.assertEqual(own["code"], 0, own)
        self.assertEqual([item["id"] for item in self.call("GET", "/system/dept/list", name=name)["data"]], [own["data"]])
        self.assertEqual(run_sql(f"SELECT name, deleted + 0 FROM system_dept WHERE id = {foreign};"), [[name, "0"]])

    def test_post(self):
        name, code = "跨租户岗位" + self.suffix, "two" + self.suffix
        foreign = run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES "
                          f"({sql_string(code)}, {sql_string(name)}, 0, 0, {self.other}); SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(self.call("GET", "/system/post/get", id=foreign), ok(None))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=1, pageSize=10, name=name), ok({"list": [], "total": 0}))
        self.assertNotIn(int(foreign), [item["id"] for item in self.call("GET", "/system/post/simple-list")["data"]])
        self.assertEqual(self.call("PUT", "/system/post/update", {"id": foreign, "name": "改", "code": "c" + self.suffix,
                                                                  "sort": 0, "status": 0}),
                         error(1002005000, "当前岗位不存在"))
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=foreign), error(1002005000, "当前岗位不存在"))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=foreign), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {foreign} AND deleted = b'0';"), 1)
        # 同名、同编码的岗位只在本租户内判重
        own = self.call("POST", "/system/post/create", {"name": name, "code": code, "sort": 0, "status": 0})
        self.assertEqual(own["code"], 0, own)


class WireTest(unittest.TestCase):
    """集合与查询参数的边界：null 成员与空集合按各接口的 Java 结果处理、@RequestParam 转换失败的文案（Spring 6.2.19 实测）、
    参数只从查询串读取。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, **query):
        return api(method, path, body, token=token, tenant_id=self.tenant_id, query=query or None)

    def test_null_members_in_request_param_lists(self):
        # 部门：全部数据权限时 null 匹配不到行，其余照常删除
        dept_1 = create_dept(self.tenant_id, "空 1 " + self.suffix)
        dept_2 = create_dept(self.tenant_id, "空 2 " + self.suffix)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", ids=f"{dept_1},,{dept_2}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_dept WHERE id IN ({dept_1}, {dept_2}) AND deleted = b'0';"), 0)
        # 部门：受限数据权限时 null 不在范围内
        _, _, username, password = granted_user(self.tenant_id, ["system:dept:delete"], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", token=token, ids=","),
                         error(1002004008, "部门(null)不在数据权限范围内，禁止操作"))
        # 岗位：null 匹配不到行
        post_id = self.call("POST", "/system/post/create", {"name": "空岗 " + self.suffix, "code": "nd" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=f",{post_id}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 0)

    def test_empty_request_param_lists(self):
        """单个 `ids=` 是空集合：只走 deleteByIds 的批删不写入也成功，先 selectByIds 的字典类型批删生成 IN () 报系统异常。"""
        post_id = self.call("POST", "/system/post/create", {"name": "空集 " + self.suffix, "code": "ne" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        for path in ("/system/post/delete-list", "/system/dept/delete-list", "/system/dict-data/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(self.call("DELETE", path, ids=""), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete-list", ids=""), SYSTEM_ERROR)
        # 受限数据权限：空集合不校验范围（validateDeptListDataScope 对空集合直接返回）
        _, _, username, password = granted_user(self.tenant_id, ["system:dept:delete"], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", token=token, ids=""), ok(True))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list"), error(400, "请求参数缺失:ids"))

    def test_request_param_mismatch_messages(self):
        prefix = "请求参数类型错误:Method parameter "
        self.assertEqual(self.call("GET", "/system/post/get", id="abc"), error(400, prefix + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"abc\"")))
        self.assertEqual(self.call("GET", "/system/dept/get", id="0x1g"), error(400, prefix + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"1g\" under radix 16")))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids="1, x ,2"), error(400, prefix + (
            "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; "
            "For input string: \"1,x,2\"")))
        self.assertEqual(self.call("GET", "/system/post/page", status="x"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' "
            "for property 'status'; For input string: \"x\""))

    def test_params_only_from_query_string(self):
        # @RequestParam 只读查询串（与表单）：JSON 请求体里的同名字段不算
        self.assertEqual(self.call("DELETE", "/system/post/delete", {"id": 1}), error(400, "请求参数缺失:id"))
        # 重复的查询参数：Long 取第一个，与 Spring 的 String[] → Long 转换一致
        post_id = self.call("POST", "/system/post/create", {"name": "重复 " + self.suffix, "code": "rp" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        self.assertEqual(request("GET", f"/admin-api/system/post/get?id={post_id}&id=1",
                                 headers=bearer(root_token(), self.tenant_id))["data"]["id"], post_id)

    def test_dept_page_whitespace_name(self):
        # 纯空白的模糊条件不加筛选（StringUtils.hasText）
        create_dept(self.tenant_id, "白 " + self.suffix)
        all_depts = self.call("GET", "/system/dept/list")["data"]
        self.assertEqual(self.call("GET", "/system/dept/list", name=" \t")["data"], all_depts)

    def test_role_page_without_validation(self):
        roles = count(f"SELECT COUNT(*) FROM system_role WHERE tenant_id = {self.tenant_id} AND deleted = b'0';")
        # 负的 pageSize（不是 -1）：分页插件不统计、不加 LIMIT
        page = self.call("GET", "/system/role/page", pageSize="-5")["data"]
        self.assertEqual((page["total"], len(page["list"])), (0, roles))
        page = self.call("GET", "/system/role/page", pageNo="", pageSize="-1")["data"]
        self.assertEqual((page["total"], len(page["list"])), (roles, roles))
        # 显式空值绑定为 null：buildPage 拆箱 NPE
        self.assertEqual(self.call("GET", "/system/role/page", pageNo=""), SYSTEM_ERROR)
        self.assertEqual(self.call("GET", "/system/role/page", pageSize=" "), SYSTEM_ERROR)
        # 纯空白的模糊条件不加筛选（StringUtils.hasText）
        self.assertEqual(self.call("GET", "/system/role/page", name=" \t", pageSize="100")["data"]["total"], roles)

    def test_role_null_members(self):
        # 批量删除角色：按顺序校验到 null 报不存在，整体不删；单个 `ids=` 是空集合
        role_id = self.call("POST", "/system/role/create", {"name": "空删角色" + self.suffix,
                                                             "code": "e2e_nd_" + self.suffix, "sort": 1,
                                                             "status": 0})["data"]
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=f"{role_id},,"),
                         error(1002002000, "角色不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE id = {role_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=""), ok(True))

        # 用户角色含 null（或空串）：Java 插入 role_id 为 NULL 失败，整体回滚；原有角色不变
        user_id = create_user(self.tenant_id, "e2enull" + self.suffix, "pass1234")
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [role_id]}), ok(True))
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [None, ""]}), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT role_id FROM system_user_role WHERE user_id = {user_id} AND deleted = b'0';"),
                         [[str(role_id)]])

        # 角色菜单含 null：Java 按租户菜单 removeIf 时去掉；menuIds 显式 null 时 NPE
        menu_id = int(create_menu("e2e null " + self.suffix, f"e2e:{self.suffix}:null", menu_type=3))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [None, menu_id]}), ok(True))
        self.assertEqual(role_menus(role_id), [menu_id])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": None}), SYSTEM_ERROR)

        # 数据权限部门含 null：Java 会把 null 存进 JSON 列，.NET 不保存 null 成员，按系统异常拒绝
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [None]}), SYSTEM_ERROR)


def operate_logs(tenant_id, log_type, biz_id):
    """该业务对象的操作日志 (sub_type, action, user_id)，按编号升序。"""
    return run_sql(f"SELECT sub_type, action, user_id FROM system_operate_log WHERE tenant_id = {tenant_id} "
                   f"AND type = {sql_string(log_type)} AND biz_id = {biz_id} ORDER BY id;")


def role_menus(role_id):
    return sorted(int(row[0]) for row in run_sql(
        f"SELECT menu_id FROM system_role_menu WHERE role_id = {role_id} AND deleted = b'0';"))


class RoleTest(unittest.TestCase):
    """角色增删改查与操作日志、授权（角色菜单、用户角色、数据范围）、内置角色保护、租户隔离与权限码。"""
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant_id = self.root["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, path, body, token=token, tenant_id=tenant_id or self.tenant_id, query=query or None)

    def test_role_logs(self):
        name, code = "e2e 角色 " + self.suffix, "e2e_log_" + self.suffix
        body = self.call("POST", "/system/role/create", {"name": name, "code": code, "sort": 1, "status": 0})
        self.assertEqual(body["code"], 0, body)
        role_id = body["data"]
        self.assertEqual(self.call("POST", "/system/role/create", {"name": name, "code": "x" + code, "sort": 1, "status": 0}),
                         error(1002002001, f"已经存在名为【{name}】的角色"))
        self.assertEqual(self.call("POST", "/system/role/create",
                                   {"name": "x" + name, "code": "super_admin", "sort": 1, "status": 0}),
                         error(1002002005, "标识【super_admin】不能使用"))
        renamed = name + "改"
        self.assertEqual(self.call("PUT", "/system/role/update",
                                   {"id": role_id, "name": renamed, "code": code, "sort": 2, "status": 0}), ok(True))
        got = self.call("GET", "/system/role/get", id=role_id)["data"]
        self.assertEqual((got["name"], got["sort"], got["type"], got["dataScope"], got["dataScopeDeptIds"]),
                         (renamed, 2, 2, 1, None))
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=role_id), ok(True))
        user = str(self.root["user_id"])
        self.assertEqual(operate_logs(self.tenant_id, "SYSTEM 角色", role_id), [
            ["创建角色", f"创建了角色【{name}】", user],
            ["更新角色", f"更新了角色【{name}】: 【角色名称】从【{name}】修改为【{renamed}】；【显示顺序】从【1】修改为【2】", user],
            ["删除角色", f"删除了角色【{renamed}】", user],
        ])
        # 操作日志分页按编号倒序，userName 取本租户用户昵称；详情不填 userName
        page = self.call("GET", "/system/operate-log/page", pageNo=1, pageSize=10, bizId=role_id, type="角色")["data"]
        self.assertEqual([item["subType"] for item in page["list"]], ["删除角色", "更新角色", "创建角色"])
        nickname = run_sql(f"SELECT nickname FROM system_users WHERE id = {user};")[0][0]
        self.assertEqual(page["list"][0]["userName"], nickname)
        self.assertEqual(page["list"][0]["requestUrl"], "/admin-api/system/role/delete")
        detail = self.call("GET", "/system/operate-log/get", id=page["list"][0]["id"])["data"]
        self.assertEqual((detail["userName"], detail["bizId"], detail["requestMethod"]), (None, role_id, "DELETE"))

    def test_system_role_and_data_scope(self):
        system_role = run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, "
                              f"tenant_id) VALUES ('内置{self.suffix}', 'sys_{self.suffix}', 0, 1, '', 0, 1, {self.tenant_id}); "
                              "SELECT LAST_INSERT_ID();")[-1][0]
        cannot = error(1002002003, "不能操作类型为系统内置的角色")
        self.assertEqual(self.call("PUT", "/system/role/update", {"id": system_role, "name": "x" + self.suffix,
                                                                  "code": "x" + self.suffix, "sort": 0, "status": 0}), cannot)
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=system_role), cannot)

        role_id = self.call("POST", "/system/role/create", {"name": "范围" + self.suffix, "code": "scope_" + self.suffix,
                                                             "sort": 1, "status": 0})["data"]

        def column():
            return run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {role_id};")[0]

        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [17, 2, 1, 17]}), ok(True))
        # Java HashSet 的遍历顺序：17 与 1 同桶按插入顺序
        self.assertEqual(column(), ["2", "[17,1,2]"])
        self.assertEqual(self.call("GET", "/system/role/get", id=role_id)["data"]["dataScopeDeptIds"], [17, 1, 2])
        # 显式 null 不改该列；缺省为空集合
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 3, "dataScopeDeptIds": None}), ok(True))
        self.assertEqual(column(), ["3", "[17,1,2]"])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 4}), ok(True))
        self.assertEqual(column(), ["4", "[]"])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 9}), invalid("数据范围必须是 [1, 2, 3, 4, 5]"))

    def test_role_menus_user_roles_and_cleanup(self):
        menu_a = int(create_menu("e2e a " + self.suffix, f"e2e:{self.suffix}:a", menu_type=3))
        menu_b = int(create_menu("e2e b " + self.suffix, f"e2e:{self.suffix}:b", menu_type=3))
        role_id = self.call("POST", "/system/role/create", {"name": "授权" + self.suffix, "code": "grant_" + self.suffix,
                                                             "sort": 1, "status": 0})["data"]
        # 系统租户：不存在的菜单被过滤
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [menu_a, menu_b, 999999999999]}), ok(True))
        self.assertEqual(sorted(self.call("GET", "/system/permission/list-role-menus", roleId=role_id)["data"]),
                         [menu_a, menu_b])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [menu_b]}), ok(True))
        self.assertEqual(role_menus(role_id), [menu_b])

        user_id = create_user(self.tenant_id, "e2egrant" + self.suffix, "pass1234")
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [role_id]}), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id), ok([role_id]))
        # 删除角色时同时删除用户、菜单授权
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=role_id), ok(True))
        self.assertEqual(role_menus(role_id), [])
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id), ok([]))

    def test_tenant_package_and_isolation(self):
        menu_a = int(create_menu("e2e pa " + self.suffix, f"e2e:{self.suffix}:pa", menu_type=3))
        menu_b = int(create_menu("e2e pb " + self.suffix, f"e2e:{self.suffix}:pb", menu_type=3))
        package_id = run_sql("INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES "
                             f"('e2e 套餐 {self.suffix}', 0, '', '[{menu_a}]'); SELECT LAST_INSERT_ID();")[-1][0]
        other = create_tenant("e2e-role-" + self.suffix)
        run_sql(f"UPDATE system_tenant SET package_id = {package_id} WHERE id = {other};")
        _, _, username, password = granted_user(other, ["system:permission:assign-role-menu", "system:role:query"])
        token = login_token(other, username, password)
        # 授权的目标角色与调用者自己的角色分开，避免收回调用者的权限
        role_id = int(create_role(other, "e2e_target_" + self.suffix))
        # 套餐只含 menu_a：授权时过滤掉套餐外的菜单
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [menu_a, menu_b]}, token=token, tenant_id=other), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-role-menus", token=token, tenant_id=other,
                                   roleId=role_id), ok([menu_a]))
        # 另一个租户的角色在根租户读不到、删不到
        self.assertEqual(self.call("GET", "/system/role/get", id=role_id), ok(None))
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=role_id), error(1002002000, "角色不存在"))
        foreign_log = run_sql("INSERT INTO system_operate_log (user_id, type, sub_type, biz_id, action, tenant_id) VALUES "
                              f"(1, 'e2e 跨租户', '查询', {role_id}, 'e2e', {other}); SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(self.call("GET", "/system/operate-log/get", id=foreign_log), ok(None))
        self.assertEqual(self.call("GET", "/system/operate-log/page", pageNo=1, pageSize=10, bizId=role_id,
                                   type="e2e 跨租户"), ok({"list": [], "total": 0}))
        # 没有 system:role:create：参数校验失败先返回 400，参数合法才轮到 403
        role = {"name": "e2e", "code": "e2e_" + self.suffix, "sort": 1, "status": 5}
        self.assertEqual(self.call("POST", "/system/role/create", role, token=token, tenant_id=other),
                         invalid("状态必须是 [0, 1]"))
        self.assertEqual(self.call("POST", "/system/role/create", {**role, "status": 0}, token=token, tenant_id=other),
                         FORBIDDEN)
        self.assertEqual(self.call("GET", "/system/operate-log/page", token=token, tenant_id=other,
                                   pageNo=1, pageSize=10), FORBIDDEN)
        # 只需登录
        self.assertEqual(self.call("GET", "/system/role/simple-list", token=token, tenant_id=other)["code"], 0)


def user_tokens(user_id):
    """该用户未删除的 (访问令牌数, 刷新令牌数)。"""
    return run_sql(f"SELECT (SELECT COUNT(*) FROM system_oauth2_access_token WHERE user_id = {user_id} AND deleted = b'0'), "
                   f"(SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = {user_id} AND deleted = b'0');")[0]


class UserTest(unittest.TestCase):
    """用户增删改查与操作日志、停用与删除吊销令牌、管理员保护、数据范围、两个租户、配额、个人中心与参数位置。
    断言来源：AdminUserServiceImpl、UserController、UserProfileController、OAuth2TokenServiceImpl#removeAccessToken。"""
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant_id = self.root["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, path, body, token=token, tenant_id=tenant_id or self.tenant_id, query=query or None)

    def info(self, token, tenant_id=None):
        return request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id or self.tenant_id))

    def test_user_logs_and_disable_revokes_tokens(self):
        dept_1 = self.call("POST", "/system/dept/create", {"name": "研发" + self.suffix, "sort": 1, "status": 0})["data"]
        dept_2 = self.call("POST", "/system/dept/create", {"name": "测试" + self.suffix, "sort": 2, "status": 0})["data"]
        username, nickname = "e2elog" + self.suffix, "日志" + self.suffix
        body = self.call("POST", "/system/user/create", {"username": username, "nickname": nickname, "password": "pass1234",
                                                         "deptId": dept_1, "postIds": [], "sex": 1})
        self.assertEqual(body["code"], 0, body)
        user_id = body["data"]
        self.assertEqual(self.call("POST", "/system/user/create", {"username": username, "nickname": "n", "password": "pass1234"}),
                         error(1002003000, "用户账号已经存在"))
        # 未传的可空列取列默认值，密码按 BCrypt 强度 4
        self.assertEqual(run_sql(f"SELECT email, mobile, avatar, LEFT(password, 7) FROM system_users WHERE id = {user_id};"),
                         [["", "", "", "$2a$04$"]])

        # 与前端一致：取回详情后整体提交，只改昵称与部门
        detail = self.call("GET", "/system/user/get", id=user_id)["data"]
        self.assertEqual((detail["deptId"], detail["deptName"], detail["postIds"]), (dept_1, "研发" + self.suffix, []))
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "postIds", "email",
                                               "mobile", "sex", "avatar")}
        renamed = nickname + "改"
        update.update(nickname=renamed, deptId=dept_2)
        self.assertEqual(self.call("PUT", "/system/user/update", update), ok(True))
        self.assertEqual(self.call("PUT", "/system/user/update-password", {"id": user_id, "password": "pass5678"}), ok(True))

        # 停用用户：吊销其全部令牌，令牌立即失效
        token = login_token(self.tenant_id, username, "pass5678")
        self.assertEqual(self.info(token)["code"], 0)
        self.assertEqual(self.call("PUT", "/system/user/update-status", {"id": user_id, "status": 1}), ok(True))
        self.assertEqual(self.info(token), UNAUTHORIZED)
        self.assertEqual(user_tokens(user_id), ["0", "0"])
        # 超级管理员不能停用、删除
        self.assertEqual(self.call("PUT", "/system/user/update-status", {"id": self.root["user_id"], "status": 1}),
                         error(1002003012, "超级管理员或租户管理员账号不能禁用"))
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=self.root["user_id"]),
                         error(1002003013, "超级管理员或租户管理员账号不能删除"))
        self.assertEqual(self.call("PUT", "/system/user/update-status", {"id": user_id, "status": 3}),
                         invalid("修改状态必须是 [0, 1]"))

        self.assertEqual(self.call("DELETE", "/system/user/delete", id=user_id), ok(True))
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=user_id), error(1002003003, "用户不存在"))
        operator = str(self.root["user_id"])
        self.assertEqual(operate_logs(self.tenant_id, "SYSTEM 用户", user_id), [
            ["创建用户", f"创建了用户【{nickname}】", operator],
            ["更新用户", f"更新了用户【{nickname}】: 【部门】从【研发{self.suffix}】修改为【测试{self.suffix}】；"
                     f"【用户昵称】从【{nickname}】修改为【{renamed}】", operator],
            ["重置用户密码", f"重置了用户【{renamed}】的密码", operator],
            ["删除用户", f"删除了用户【{renamed}】", operator],
        ])

    def test_idempotent_disable_and_delete_revoke_tokens(self):
        # Java updateById 按匹配行数判断，状态本来就是禁用时再次禁用也吊销令牌
        username = "e2eidem" + self.suffix
        user_id = self.call("POST", "/system/user/create", {"username": username, "nickname": "幂等" + self.suffix,
                                                            "password": "pass1234"})["data"]
        token = login_token(self.tenant_id, username, "pass1234")
        run_sql(f"UPDATE system_users SET status = 1 WHERE id = {user_id};")
        self.assertEqual(self.call("PUT", "/system/user/update-status", {"id": user_id, "status": 1}), ok(True))
        self.assertEqual(self.info(token), UNAUTHORIZED)
        self.assertEqual(user_tokens(user_id), ["0", "0"])

        # 删除用户同样吊销令牌，并清理用户角色、岗位
        run_sql(f"UPDATE system_users SET status = 0 WHERE id = {user_id};")
        token = login_token(self.tenant_id, username, "pass1234")
        role_id = create_role(self.tenant_id, "e2e_ud_" + self.suffix)
        grant_role(user_id, role_id, self.tenant_id)
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=user_id), ok(True))
        self.assertEqual(self.info(token), UNAUTHORIZED)
        self.assertEqual(user_tokens(user_id), ["0", "0"])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_user_role WHERE user_id = {user_id} AND deleted = b'0';"), 0)

    def test_data_scope_and_queries(self):
        parent = create_dept(self.tenant_id, "父" + self.suffix)
        child = create_dept(self.tenant_id, "子" + self.suffix, parent_id=parent)
        in_child = self.call("POST", "/system/user/create", {"username": "e2ec" + self.suffix, "nickname": "子用户" + self.suffix,
                                                             "password": "pass1234", "deptId": child})["data"]
        # 部门条件包含子部门
        page = self.call("GET", "/system/user/page", pageNo=1, pageSize=10, deptId=parent)["data"]
        self.assertEqual(([item["id"] for item in page["list"]], page["total"]), ([in_child], 1))
        self.assertEqual(self.call("GET", "/system/user/page", pageNo=1, pageSize=10, username="e2ec" + self.suffix,
                                   status=1), ok({"list": [], "total": 0}))
        nickname = self.call("GET", "/system/user/list-by-nickname", nickname=" 子用户" + self.suffix + " ")["data"]
        self.assertEqual([item["id"] for item in nickname], [in_child])
        self.assertEqual(self.call("GET", "/system/user/list-by-nickname", nickname=" "), ok([]))
        self.assertEqual(self.call("GET", "/system/user/list-by-nickname"), error(400, "请求参数缺失:nickname"))
        simple = self.call("GET", "/system/user/simple-list", deptId=child)["data"]
        self.assertEqual([(item["id"], item["deptName"]) for item in simple], [(in_child, "子" + self.suffix)])

        # 仅本人：分页只有自己，读不到、改不了别人
        user_id, _, username, password = granted_user(self.tenant_id, ["system:user:query", "system:user:update"],
                                                      data_scope=5)
        token = login_token(self.tenant_id, username, password)
        page = self.call("GET", "/system/user/page", token=token, pageNo=1, pageSize=10)["data"]
        self.assertEqual(([item["id"] for item in page["list"]], page["total"]), ([int(user_id)], 1))
        self.assertEqual(self.call("GET", "/system/user/get", token=token, id=in_child), ok(None))
        self.assertEqual(self.call("PUT", "/system/user/update-status", {"id": in_child, "status": 1}, token=token),
                         error(1002003003, "用户不存在"))
        # 没有 system:user:create：参数校验先于权限
        self.assertEqual(self.call("POST", "/system/user/create", {"username": "a!", "nickname": "n"}, token=token)["code"], 400)
        self.assertEqual(self.call("POST", "/system/user/create", {"username": "e2ex" + self.suffix, "nickname": "n",
                                                                   "password": "pass1234"}, token=token), FORBIDDEN)
        self.assertEqual(self.call("POST", "/system/user/create", {"username": "e2ex" + self.suffix, "nickname": "n"}),
                         invalid("密码不能为空"))
        self.assertEqual(self.call("GET", "/system/user/page", pageNo=0), invalid("页码最小值为 1"))

    def test_two_tenants_and_quota(self):
        other = create_tenant("e2e-user-" + self.suffix)
        own_post = self.call("POST", "/system/post/create", {"name": "本岗" + self.suffix, "code": "up" + self.suffix,
                                                             "sort": 0, "status": 0})["data"]
        foreign_post = run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES "
                               f"('fp{self.suffix}', '外岗{self.suffix}', 0, 0, {other}); SELECT LAST_INSERT_ID();")[-1][0]
        foreign_user = create_user(other, "e2ef" + self.suffix, "pass1234")
        self.assertEqual(self.call("GET", "/system/user/get", id=foreign_user), ok(None))
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=foreign_user), error(1002003003, "用户不存在"))
        # 用户名只在本租户内判重；别的租户的岗位不能分配
        user = {"username": "e2ef" + self.suffix, "nickname": "n", "password": "pass1234", "postIds": [int(foreign_post)]}
        self.assertEqual(self.call("POST", "/system/user/create", user), error(1002005000, "当前岗位不存在"))
        self.assertEqual(self.call("POST", "/system/user/create", {**user, "postIds": [None]}),
                         error(1002005000, "当前岗位不存在"))
        user_id = self.call("POST", "/system/user/create", {**user, "postIds": [own_post]})["data"]
        run_sql(f"INSERT INTO system_user_post (user_id, post_id, tenant_id) VALUES ({user_id}, {foreign_post}, {other});")

        def user_posts():
            return run_sql(f"SELECT post_id, tenant_id FROM system_user_post WHERE user_id = {user_id} AND deleted = b'0' ORDER BY id;")

        detail = self.call("GET", "/system/user/get", id=user_id)["data"]
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "email", "mobile", "sex", "avatar")}
        self.assertEqual(self.call("PUT", "/system/user/update", {**update, "postIds": []}), ok(True))
        self.assertEqual(user_posts(), [[str(foreign_post), str(other)]])
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=user_id), ok(True))
        self.assertEqual(user_posts(), [[str(foreign_post), str(other)]])

        # 租户账号配额：按租户内的用户数比较
        _, _, username, password = granted_user(other, ["system:user:create"])
        token = login_token(other, username, password)
        run_sql(f"UPDATE system_tenant SET account_count = 2 WHERE id = {other};")
        self.assertEqual(self.call("POST", "/system/user/create", {"username": "e2eq" + self.suffix, "nickname": "n",
                                                                   "password": "pass1234"}, token=token, tenant_id=other),
                         error(1002003008, "创建用户失败，原因：超过租户最大租户配额(2)！"))
        run_sql(f"UPDATE system_tenant SET account_count = 3 WHERE id = {other};")
        self.assertEqual(self.call("POST", "/system/user/create", {"username": "e2eq" + self.suffix, "nickname": "n",
                                                                   "password": "pass1234"}, token=token, tenant_id=other)["code"], 0)

    def test_wire_and_profile(self):
        user_id = create_user(self.tenant_id, "e2end" + self.suffix, "pass1234")
        # 批删含 null 成员：Java 清理缓存时键为 null，整体回滚
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=f"{user_id},,"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=""), ok(True))
        self.assertEqual(self.call("GET", "/system/user/list", ids=""), ok([]))
        self.assertEqual([item["id"] for item in self.call("GET", "/system/user/list", ids=f"{user_id}")["data"]], [int(user_id)])
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=f"{user_id}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 0)
        # @RequestParam 只读查询串
        self.assertEqual(self.call("DELETE", "/system/user/delete", {"id": user_id}), error(400, "请求参数缺失:id"))

        # 个人中心：用自己的令牌，不受数据权限约束
        profile_user, _, username, password = granted_user(self.tenant_id, [], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        profile = self.call("GET", "/system/user/profile/get", token=token)["data"]
        self.assertEqual((profile["id"], profile["username"], profile["dept"], profile["posts"], len(profile["roles"])),
                         (int(profile_user), username, None, None, 1))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8x/a.png"}, token=token),
                         invalid("头像地址格式不正确"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"mobile": "1"}, token=token),
                         invalid("手机号长度必须 11 位"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"nickname": "我" + self.suffix,
                                                                          "avatar": "http://a.com:8080/a.png"}, token=token),
                         ok(True))
        self.assertEqual(run_sql(f"SELECT nickname, avatar, updater FROM system_users WHERE id = {profile_user};"),
                         [["我" + self.suffix, "http://a.com:8080/a.png", str(profile_user)]])
        self.assertEqual(self.call("PUT", "/system/user/profile/update-password",
                                   {"oldPassword": "wrong123", "newPassword": "pass5678"}, token=token),
                         error(1002003005, "用户密码校验失败"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update-password",
                                   {"oldPassword": password, "newPassword": "pass5678"}, token=token), ok(True))
        login_token(self.tenant_id, username, "pass5678")


class TenantAdminTest(unittest.TestCase):
    """租户与套餐管理：创建租户整体回滚、新租户里的管理员与操作日志、套餐改菜单与换套餐的传播、系统租户与在用套餐的保护。
    断言来源：TenantServiceImpl、TenantPackageServiceImpl（与 e2e/go 同名用例一致）。"""
    maxDiff = None

    def test_create_rollback_and_package_propagation(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = create_menu("e2e 套餐 1 " + suffix, f"e2e:{suffix}:one", menu_type=3)
        menu_2 = create_menu("e2e 套餐 2 " + suffix, f"e2e:{suffix}:two", menu_type=3)
        menu_3 = create_menu("e2e 套餐 3 " + suffix, f"e2e:{suffix}:three", menu_type=3)
        package = api("POST", "/system/tenant-package/create",
                      {"name": "e2e 套餐 " + suffix, "status": 0, "menuIds": [int(menu_1), int(menu_2)]},
                      tenant_id=root_tenant)
        self.assertEqual(package["code"], 0, package)
        package_id = package["data"]
        name, username = "e2e-tenant-" + suffix, "e2eadm" + suffix
        tenant = {"name": name, "contactName": "联系人" + suffix, "status": 0, "websites": [],
                  "packageId": package_id, "expireTime": 4070908800000, "accountCount": 0,
                  "username": username, "password": "pass1234"}

        # 配额为 0：创建管理员失败，租户、角色、用户整体回滚，也不写角色、用户的成功日志
        last_role = count("SELECT COALESCE(MAX(id), 0) FROM system_role;")
        last_log = count("SELECT COALESCE(MAX(id), 0) FROM system_operate_log;")
        self.assertEqual(api("POST", "/system/tenant/create", tenant, tenant_id=root_tenant),
                         error(1002003008, "创建用户失败，原因：超过租户最大租户配额(0)！"))
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), [["0"]])
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"),
                         [["0"]])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE id > {last_role};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_operate_log WHERE id > {last_log} "
                               "AND type IN ('SYSTEM 角色', 'SYSTEM 用户');"), 0)

        body = api("POST", "/system/tenant/create", {**tenant, "accountCount": 5}, tenant_id=root_tenant)
        self.assertEqual(body["code"], 0, body)
        tenant_id = body["data"]
        self.assertEqual(api("POST", "/system/tenant/create", {**tenant, "accountCount": 5}, tenant_id=root_tenant),
                         error(1002015004, f"名字为【{name}】的租户已存在"))
        admin_id, contact_user = run_sql(
            f"SELECT u.id, t.contact_user_id FROM system_users u JOIN system_tenant t ON t.id = u.tenant_id "
            f"WHERE u.username = {sql_string(username)} AND u.tenant_id = {tenant_id};")[0]
        self.assertEqual(admin_id, contact_user)
        admin_role = run_sql(f"SELECT id, name, type, remark FROM system_role WHERE tenant_id = {tenant_id} "
                             "AND code = 'tenant_admin';")
        self.assertEqual([row[1:] for row in admin_role], [["租户管理员", "1", "系统自动生成"]])
        admin_role_id = admin_role[0][0]
        self.assertEqual(role_menus(admin_role_id), sorted([int(menu_1), int(menu_2)]))
        # 角色与用户的创建日志记在新租户下
        self.assertEqual([row[0] for row in operate_logs(tenant_id, "SYSTEM 角色", admin_role_id)], ["创建角色"])
        self.assertEqual([row[0] for row in operate_logs(tenant_id, "SYSTEM 用户", admin_id)], ["创建用户"])

        token = login_token(tenant_id, username, "pass1234")
        info = request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id))
        self.assertEqual(sorted(info["data"]["permissions"]), sorted([f"e2e:{suffix}:one", f"e2e:{suffix}:two"]))

        # 套餐换菜单：租户管理员换成套餐菜单，其它角色只保留与套餐的交集
        ordinary = create_role(tenant_id, "e2e_ord_" + suffix)
        grant_menu(ordinary, menu_1, tenant_id)
        grant_menu(ordinary, menu_2, tenant_id)
        self.assertEqual(api("PUT", "/system/tenant-package/update",
                             {"id": package_id, "name": "e2e 套餐 " + suffix, "status": 0,
                              "menuIds": [int(menu_1), int(menu_3)]}, tenant_id=root_tenant), ok(True))
        self.assertEqual(role_menus(admin_role_id), sorted([int(menu_1), int(menu_3)]))
        self.assertEqual(role_menus(ordinary), [int(menu_1)])
        self.assertEqual(api("DELETE", "/system/tenant-package/delete", query={"id": package_id},
                             tenant_id=root_tenant),
                         error(1002016001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"))
        # 套餐编号 0 的系统租户不能删除（另建一个，不动根管理员所在租户）
        system_tenant = create_tenant("e2e-system-" + suffix)
        self.assertEqual(api("DELETE", "/system/tenant/delete", query={"id": system_tenant}, tenant_id=root_tenant),
                         error(1002015003, "系统租户不能进行修改、删除等操作！"))
        self.assertEqual(api("DELETE", "/system/tenant/delete", query={"id": tenant_id}, tenant_id=root_tenant),
                         ok(True))

    def test_wire_and_permissions(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        # 套餐菜单含 null：Java 会把 null 存进 JSON 列，.NET 不保存 null 成员，按系统异常拒绝
        self.assertEqual(api("POST", "/system/tenant-package/create",
                             {"name": "e2e null " + suffix, "status": 0, "menuIds": [None]}, tenant_id=root_tenant),
                         SYSTEM_ERROR)
        self.assertEqual(api("DELETE", "/system/tenant/delete-list", query={"ids": ","}, tenant_id=root_tenant),
                         error(1002015000, "租户不存在"))
        for path in ("/system/tenant/delete-list", "/system/tenant-package/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(api("DELETE", path, query={"ids": ""}, tenant_id=root_tenant), ok(True))
        # 只需登录：套餐精简列表；没有权限码时参数合法才轮到 403
        _, _, username, password = granted_user(root_tenant, [])
        token = login_token(root_tenant, username, password)
        self.assertEqual(api("GET", "/system/tenant-package/simple-list", token=token, tenant_id=root_tenant)["code"], 0)
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": "x", "status": 3, "menuIds": []},
                             token=token, tenant_id=root_tenant), invalid("状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": "x", "status": 0, "menuIds": []},
                             token=token, tenant_id=root_tenant), FORBIDDEN)
        self.assertEqual(api("GET", "/system/tenant/page", token=token, tenant_id=root_tenant,
                             query={"pageNo": 1, "pageSize": 10}), FORBIDDEN)


class PackageConsistencyTest(unittest.TestCase):
    """套餐缩减与角色菜单分配、换套餐与原套餐改菜单并发（.NET 与 Go 的增强：分配在事务里对租户行、套餐行加共享锁后过滤，
    套餐更新先锁套餐行、换套餐先锁租户行再按编号升序锁两个套餐行，READ_COMMITTED）。另一个 MySQL 会话在事务里持锁数秒，
    模拟正在进行的套餐改动或角色菜单分配。与 e2e/go 同名用例一致。"""
    maxDiff = None

    @staticmethod
    def hold(sql):
        """在后台会话执行（含 DO SLEEP 的）事务，确认它已持锁后返回线程（不用固定等待，机器繁忙时会抢跑）。"""
        return hold_sql(sql)

    def test_assign_and_shrink_serialize(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = int(create_menu("e2e 并发 1 " + suffix, f"e2e:{suffix}:c1", menu_type=3))
        menu_2 = int(create_menu("e2e 并发 2 " + suffix, f"e2e:{suffix}:c2", menu_type=3))
        package_name = "e2e 并发套餐 " + suffix
        package_id = api("POST", "/system/tenant-package/create",
                         {"name": package_name, "status": 0, "menuIds": [menu_1, menu_2]}, tenant_id=root_tenant)["data"]
        tenant_id = run_sql(
            "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) "
            f"VALUES ({sql_string('e2e-并发-' + suffix)}, 'e2e', 0, '', {package_id}, '2099-01-01 00:00:00', 100); "
            "SELECT LAST_INSERT_ID();")[-1][0]
        _, _, username, password = granted_user(tenant_id, ["system:permission:assign-role-menu"])
        token = login_token(tenant_id, username, password)
        role_id = create_role(tenant_id, "e2e_cc_" + suffix)

        # 1. 套餐缩减先持有套餐行写锁：分配等它提交，按缩减后的菜单过滤
        thread = self.hold(f"BEGIN; SELECT id FROM system_tenant_package WHERE id = {package_id} FOR UPDATE; "
                           f"DO SLEEP(3); UPDATE system_tenant_package SET menu_ids = '[{menu_1}]' "
                           f"WHERE id = {package_id}; COMMIT;")
        body = api("POST", "/system/permission/assign-role-menu", {"roleId": int(role_id), "menuIds": [menu_1, menu_2]},
                   token=token, tenant_id=tenant_id)
        thread.join()
        self.assertEqual(body, ok(True))
        self.assertEqual(role_menus(role_id), [menu_1])

        # 2. 分配先持有租户行、套餐行共享锁并写入授权：套餐更新等它提交后读到这条授权并按新菜单收回
        self.assertEqual(api("PUT", "/system/tenant-package/update", {"id": package_id, "name": package_name,
                                                                       "status": 0, "menuIds": [menu_1, menu_2]},
                             tenant_id=root_tenant), ok(True))
        thread = self.hold(f"BEGIN; SELECT id FROM system_tenant WHERE id = {tenant_id} FOR SHARE; "
                           f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR SHARE; "
                           "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                           f"VALUES ({role_id}, {menu_2}, {tenant_id}); DO SLEEP(3); COMMIT;")
        body = api("PUT", "/system/tenant-package/update", {"id": package_id, "name": package_name, "status": 0,
                                                            "menuIds": [menu_1]}, tenant_id=root_tenant)
        thread.join()
        self.assertEqual(body, ok(True))
        self.assertEqual(role_menus(role_id), [menu_1])

    def test_switch_package_and_old_package_update_serialize(self):
        """租户换套餐时对原、新套餐行按编号升序加共享锁：与原套餐的改菜单传播串行，最终授权与所属套餐一致。"""
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1, menu_2, menu_3, menu_4 = (
            int(create_menu(f"e2e 换套餐 {i} {suffix}", f"e2e:{suffix}:s{i}", menu_type=3)) for i in (1, 2, 3, 4))
        old_name, new_name = "e2e 原套餐 " + suffix, "e2e 新套餐 " + suffix
        old_id = api("POST", "/system/tenant-package/create",
                     {"name": old_name, "status": 0, "menuIds": [menu_1, menu_2]}, tenant_id=root_tenant)["data"]
        new_id = api("POST", "/system/tenant-package/create",
                     {"name": new_name, "status": 0, "menuIds": [menu_3]}, tenant_id=root_tenant)["data"]
        self.assertLess(old_id, new_id)

        def tenant_on(package_id, name):
            tenant_id = run_sql(
                "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, "
                f"account_count) VALUES ({sql_string(name)}, 'e2e', 0, '', {package_id}, '2099-01-01 00:00:00', 100); "
                "SELECT LAST_INSERT_ID();")[-1][0]
            admin_role = create_role(tenant_id, "tenant_admin", name="租户管理员")
            for menu in (menu_1, menu_2):
                grant_menu(admin_role, menu, tenant_id)
            return tenant_id, admin_role

        def switch(tenant_id, name, package_id):
            return api("PUT", "/system/tenant/update",
                       {"id": int(tenant_id), "name": name, "contactName": "e2e", "status": 0, "websites": [],
                        "packageId": package_id, "expireTime": 4070908800000, "accountCount": 100},
                       tenant_id=root_tenant)

        # 1. 原套餐加菜单先持有套餐行写锁，按换套餐之前的枚举给该租户管理员写入新菜单：换套餐等它提交，
        #    再整体换成新套餐的菜单（不加原套餐锁时换套餐先提交，迟到的 menu_4 会留在管理员上）
        name = "e2e-换套餐1-" + suffix
        tenant_id, admin_role = tenant_on(old_id, name)
        thread = self.hold(f"BEGIN; SELECT id FROM system_tenant_package WHERE id = {old_id} FOR UPDATE; "
                           f"SELECT id FROM system_tenant WHERE package_id = {old_id}; DO SLEEP(3); "
                           "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                           f"VALUES ({admin_role}, {menu_4}, {tenant_id}); COMMIT;")
        body = switch(tenant_id, name, new_id)
        thread.join()
        self.assertEqual(body, ok(True))
        self.assertEqual(role_menus(admin_role), [menu_3])

        # 2. 换套餐先持有租户行写锁与两个套餐行共享锁：原套餐改菜单等它提交后重新枚举，已不包含该租户
        name = "e2e-换套餐2-" + suffix
        tenant_id, admin_role = tenant_on(old_id, name)
        thread = self.hold(f"BEGIN; SELECT id FROM system_tenant WHERE id = {tenant_id} FOR UPDATE; "
                           f"SELECT id FROM system_tenant_package WHERE id IN ({old_id}, {new_id}) ORDER BY id "
                           f"FOR SHARE; UPDATE system_tenant SET package_id = {new_id} WHERE id = {tenant_id}; "
                           f"UPDATE system_role_menu SET deleted = b'1' WHERE role_id = {admin_role}; "
                           "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                           f"VALUES ({admin_role}, {menu_3}, {tenant_id}); DO SLEEP(3); COMMIT;")
        body = api("PUT", "/system/tenant-package/update",
                   {"id": old_id, "name": old_name, "status": 0, "menuIds": [menu_1]}, tenant_id=root_tenant)
        thread.join()
        self.assertEqual(body, ok(True))
        self.assertEqual(role_menus(admin_role), [menu_3])
        self.assertEqual(run_sql(f"SELECT package_id FROM system_tenant WHERE id = {tenant_id};"), [[str(new_id)]])

        # 3. 原套餐编号更大（先锁新套餐、再锁原套餐）：同样等原套餐的改菜单提交后再换成新套餐（此时为 [menu_1]）
        name = "e2e-换套餐3-" + suffix
        tenant_id, admin_role = tenant_on(new_id, name)
        thread = self.hold(f"BEGIN; SELECT id FROM system_tenant_package WHERE id = {new_id} FOR UPDATE; "
                           f"SELECT id FROM system_tenant WHERE package_id = {new_id}; DO SLEEP(3); "
                           "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                           f"VALUES ({admin_role}, {menu_4}, {tenant_id}); COMMIT;")
        body = switch(tenant_id, name, old_id)
        thread.join()
        self.assertEqual(body, ok(True))
        self.assertEqual(role_menus(admin_role), [menu_1])


if __name__ == "__main__":
    unittest.main()
