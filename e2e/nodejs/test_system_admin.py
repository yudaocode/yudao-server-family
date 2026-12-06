"""System 管理端的 HTTP E2E（主实例）：参数校验先于权限、两个租户隔离、部门数据范围，以及部门、岗位、字典的增删改查
菜单、角色、授权与角色操作日志，以及 @RequestParam / JSON 集合的边界。断言沿用 e2e/go/test_system_admin.py 的同名
用例（同一 Java 基线），以及用户管理（数据范围、令牌吊销、操作日志）、租户与租户套餐管理（创建租户整体回滚、
套餐变更传播与并发串行、过期时间的几种输入）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- PermissionServiceImpl#getDeptDataPermission、DeptDataPermissionRule（部门表按 id，都不满足时 null = null）、
  DeptServiceImpl#validateDeptListDataScope
- DeptServiceImpl、PostServiceImpl、DictTypeServiceImpl、DictDataServiceImpl、MenuServiceImpl、RoleServiceImpl、
  PermissionServiceImpl 与 ErrorCodeConstants 的业务码与文案；RoleServiceImpl 的 @LogRecord 文案（mzt-biz-log _DIFF）
- Spring MVC 在 @PreAuthorize 之前完成参数绑定与 @Valid 校验；Spring 6.2.19 的 @RequestParam 转换文案
"""

import secrets
import unittest
import urllib.parse

from e2e_support import create_menu, create_role, create_tenant, create_user, grant_menu, grant_role, \
    hold_transaction, request, root_admin, run_sql, sql_string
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


def operate_logs(tenant_id, log_type, biz_id):
    """该业务对象的操作日志 (sub_type, action, user_id)，按编号升序。"""
    return run_sql(f"SELECT sub_type, action, user_id FROM system_operate_log WHERE tenant_id = {tenant_id} "
                   f"AND type = {sql_string(log_type)} AND biz_id = {biz_id} ORDER BY id;")


def role_menus(role_id):
    return sorted(int(row[0]) for row in run_sql(
        f"SELECT menu_id FROM system_role_menu WHERE role_id = {role_id} AND deleted = b'0';"))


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

    def test_validation_before_permission(self):
        tenant_id = create_tenant("e2e-perm-" + tag())
        _, _, username, password = granted_user(tenant_id, ["system:dept:query"])
        token = login_token(tenant_id, username, password)
        # 请求体校验失败先返回 400，合法才轮到 403
        self.assertEqual(api("POST", "/system/dept/create", {"name": " ", "sort": 1, "status": 0}, token, tenant_id),
                         invalid("部门名称不能为空"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": "d", "sort": 1, "status": 0}, token, tenant_id),
                         FORBIDDEN)
        # 查询对象的 @Validated 与 @RequestParam 缺参同样先于权限
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_id, query={"pageSize": 0}),
                         invalid("每页条数最小值为 1"))
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_id), FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/post/delete", token=token, tenant_id=tenant_id),
                         error(400, "请求参数缺失:id"))
        self.assertEqual(api("DELETE", "/system/post/delete", token=token, tenant_id=tenant_id, query={"id": 1}),
                         FORBIDDEN)
        # 有权限码的接口照常；只要求登录的精简列表不需要权限码
        self.assertEqual(api("GET", "/system/dept/list", token=token, tenant_id=tenant_id)["code"], 0)
        self.assertEqual(api("GET", "/system/post/simple-list", token=token, tenant_id=tenant_id)["code"], 0)
        self.assertEqual(api("GET", "/system/dict-data/simple-list", token=token, tenant_id=tenant_id)["code"], 0)
        self.assertEqual(api("GET", "/system/dict-type/page", token=token, tenant_id=tenant_id), FORBIDDEN)

    def test_single_field_validation(self):
        root_tenant = root_admin()["tenant_id"]
        cases = (
            ("/system/dept/create", {"name": "x" * 31, "sort": 1, "status": 0}, "部门名称长度不能超过 30 个字符"),
            ("/system/dept/create", {"name": "x", "status": 0}, "显示顺序不能为空"),
            ("/system/dept/create", {"name": "x", "sort": 1, "status": 0, "email": "x"}, "邮箱格式不正确"),
            ("/system/dept/create", {"name": "x", "sort": 1, "status": 2}, "修改状态必须是 [0, 1]"),
            ("/system/post/create", {"name": "x", "code": "c" * 65, "sort": 1}, "岗位编码长度不能超过64个字符"),
            ("/system/post/create", {"name": "x", "code": "c", "sort": 1, "status": 3}, "必须在指定范围 [0, 1]"),
            ("/system/dict-type/create", {"name": "x", "status": 0}, "字典类型不能为空"),
            ("/system/dict-data/create", {"sort": 1, "label": "l", "value": " ", "dictType": "t", "status": 0},
             "字典键值不能为空"),
        )
        for path, body, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(api("POST", path, body, tenant_id=root_tenant), invalid(msg))
        self.assertEqual(api("GET", "/system/dict-type/page", query={"type": "t" * 101}, tenant_id=root_tenant),
                         invalid("字典类型类型长度不能超过100个字符"))
        self.assertEqual(api("GET", "/system/dict-data/page", query={"status": 2}, tenant_id=root_tenant),
                         invalid("修改状态必须是 [0, 1]"))


class DataScopeTest(unittest.TestCase):
    maxDiff = None

    def test_five_data_scopes_on_depts(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-scope-" + suffix)
        dept_a = create_dept(tenant_id, "A" + suffix)
        dept_a1 = create_dept(tenant_id, "A1" + suffix, parent_id=dept_a)
        dept_b = create_dept(tenant_id, "B" + suffix)
        viewer, role_id, username, password = granted_user(
            tenant_id, ["system:dept:query", "system:dept:delete", "system:dept:update"])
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

        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        # 范围外的部门：读不到、改不到
        self.assertEqual(api("GET", "/system/dept/get", token=token, tenant_id=tenant_id, query={"id": dept_b}),
                         ok(None))
        self.assertEqual(api("PUT", "/system/dept/update", {"id": dept_b, "name": "改", "sort": 1, "status": 0},
                             token, tenant_id), error(1002004002, "当前部门不存在"))
        # 批量删除部门先校验每个部门都在数据范围内，避免「部分成功」
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_a},{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_dept WHERE id IN ({dept_a}, {dept_b});"),
                         [["0"], ["0"]])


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
        self.assertEqual(self.call("POST", "/system/dept/create",
                                   {"name": "孤" + self.suffix, "parentId": 999_999_999, "sort": 2, "status": 0}),
                         error(1002004001, "父级部门不存在"))
        self.assertEqual(self.call("PUT", "/system/dept/update",
                                   {"id": parent, "name": "父" + self.suffix, "parentId": parent, "sort": 1,
                                    "status": 0}), error(1002004004, "不能设置自己为父部门"))
        self.assertEqual(self.call("PUT", "/system/dept/update",
                                   {"id": parent, "name": "父" + self.suffix, "parentId": child, "sort": 1,
                                    "status": 0}), error(1002004007, "不能设置自己的子部门为父部门"))
        self.assertEqual(self.call("DELETE", "/system/dept/delete", id=parent),
                         error(1002004003, "存在子部门，无法删除"))
        got = self.call("GET", "/system/dept/get", id=child)["data"]
        self.assertEqual(sorted(got), ["createTime", "email", "id", "leaderUserId", "name", "parentId", "phone",
                                       "sort", "status"])
        self.assertEqual((got["id"], got["parentId"], got["name"], got["email"]), (child, parent, "子" + self.suffix, None))
        self.assertIsInstance(got["createTime"], int)
        simple = self.call("GET", "/system/dept/simple-list")["data"]
        self.assertIn({"id": child, "name": "子" + self.suffix, "parentId": parent}, simple)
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
        # status 为 null：Java 插入违反 NOT NULL，按系统异常
        self.assertEqual(self.call("POST", "/system/post/create",
                                   {"name": "n" + self.suffix, "code": "n" + self.suffix, "sort": 1}), SYSTEM_ERROR)
        page = self.call("GET", "/system/post/page", pageNo=1, pageSize=10, code="post_" + self.suffix)["data"]
        self.assertEqual((page["total"], page["list"][0]["id"]), (1, post_id))
        self.assertEqual(self.call("PUT", "/system/post/update", {**body, "id": post_id, "remark": "备注"}), ok(True))
        self.assertEqual(self.call("GET", "/system/post/get", id=post_id)["data"]["remark"], "备注")
        self.assertIn({"id": post_id, "name": "岗位" + self.suffix}, self.call("GET", "/system/post/simple-list")["data"])
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=post_id), ok(True))
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=post_id), error(1002005000, "当前岗位不存在"))

    def test_dict(self):
        dict_type = "e2e_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "字典" + self.suffix, "type": dict_type, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "另一个" + self.suffix, "type": dict_type, "status": 0}),
                         error(1002006004, "已经存在该类型的字典类型"))
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "字典" + self.suffix, "type": "o" + dict_type, "status": 0}),
                         error(1002006003, "已经存在该名字的字典类型"))
        data_id = self.call("POST", "/system/dict-data/create",
                            {"sort": 1, "label": "甲", "value": "a", "dictType": dict_type, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/dict-data/create",
                                   {"sort": 2, "label": "乙", "value": "a", "dictType": dict_type, "status": 0}),
                         error(1002007003, "已经存在该值的字典数据"))
        simple = self.call("GET", "/system/dict-data/simple-list")["data"]
        # 插入时跳过 null 字段，color_type、css_class 取库默认值空串
        self.assertIn({"dictType": dict_type, "value": "a", "label": "甲", "colorType": "", "cssClass": ""}, simple)
        # 更新时 css_class 总是写入（FieldStrategy.ALWAYS），color_type 为 null 不写
        self.assertEqual(self.call("PUT", "/system/dict-data/update",
                                   {"id": data_id, "sort": 1, "label": "甲", "value": "a", "dictType": dict_type,
                                    "status": 0}), ok(True))
        got = self.call("GET", "/system/dict-data/get", id=data_id)["data"]
        self.assertEqual((got["colorType"], got["cssClass"]), ("", None))
        page = self.call("GET", "/system/dict-data/page", pageNo=1, pageSize=10, dictType=dict_type)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [data_id]))
        self.assertIn({"id": type_id, "name": "字典" + self.suffix, "type": dict_type},
                      self.call("GET", "/system/dict-type/simple-list")["data"])
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete", id=type_id),
                         error(1002006005, "无法删除，该字典类型还有字典数据"))
        self.assertEqual(self.call("DELETE", "/system/dict-data/delete", id=data_id), ok(True))
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete", id=type_id), ok(True))
        # 删除后同名类型可以再建（删除时写入 deleted_time）
        self.assertEqual(self.call("POST", "/system/dict-type/create",
                                   {"name": "字典" + self.suffix, "type": dict_type, "status": 0})["code"], 0)

    def test_dict_type_page_time_range(self):
        dict_type = "e2e_tr_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "区间" + self.suffix, "type": dict_type, "status": 0})["data"]
        query = {"pageNo": 1, "pageSize": 10, "type": dict_type}
        hit = self.call("GET", "/system/dict-type/page", **query,
                        **{"createTime[0]": "2000-01-01 00:00:00", "createTime[1]": "2099-01-01 00:00:00"})["data"]
        self.assertEqual([item["id"] for item in hit["list"]], [type_id])
        miss = self.call("GET", "/system/dict-type/page", **query, createTime=["2000-01-01 00:00:00",
                                                                               "2000-01-02 00:00:00"])
        self.assertEqual(miss, ok({"list": [], "total": 0}))
        bad = self.call("GET", "/system/dict-type/page", **query, createTime="2000-01-01")
        self.assertEqual(bad["code"], 400)
        self.assertIn("for property 'createTime'", bad["msg"])

    def test_menu_and_role_menu(self):
        base = {"type": 1, "sort": 1, "parentId": 0, "path": "/e2e-" + self.suffix, "status": 0}
        parent = self.call("POST", "/system/menu/create", {**base, "name": "目录" + self.suffix})["data"]
        self.assertEqual(self.call("POST", "/system/menu/create", {**base, "name": "目录" + self.suffix}),
                         error(1002001000, "已经存在该名字的菜单"))
        button = self.call("POST", "/system/menu/create",
                           {"name": "按钮" + self.suffix, "permission": f"e2e:{self.suffix}:btn", "type": 3,
                            "sort": 1, "parentId": parent, "status": 0})["data"]
        # 按钮不能做父菜单；不能设置自己为父菜单
        self.assertEqual(self.call("POST", "/system/menu/create",
                                   {**base, "name": "孙" + self.suffix, "parentId": button}),
                         error(1002001005, "父菜单的类型必须是目录或者菜单"))
        self.assertEqual(self.call("PUT", "/system/menu/update",
                                   {**base, "id": parent, "name": "目录" + self.suffix, "parentId": parent}),
                         error(1002001002, "不能设置自己为父菜单"))
        got = self.call("GET", "/system/menu/get", id=button)["data"]
        # 按钮的组件、组件名、图标、路由地址置空串；可空的位列取库默认值
        self.assertEqual((got["path"], got["icon"], got["component"], got["componentName"], got["visible"],
                          got["keepAlive"], got["alwaysShow"]), ("", "", "", "", True, True, True))
        self.assertIn({"id": button, "name": "按钮" + self.suffix, "parentId": parent, "type": 3},
                      self.call("GET", "/system/menu/simple-list")["data"])
        self.assertEqual([item["id"] for item in self.call("GET", "/system/menu/list", name=self.suffix)["data"]],
                         [parent, button])
        self.assertEqual(self.call("DELETE", "/system/menu/delete", id=parent),
                         error(1002001004, "存在子菜单，无法删除"))
        role_id = self.call("POST", "/system/role/create",
                            {"name": "菜单角色" + self.suffix, "code": "menu_" + self.suffix, "sort": 1,
                             "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [parent, button]}), ok(True))
        self.assertEqual(sorted(self.call("GET", "/system/permission/list-role-menus", roleId=role_id)["data"]),
                         sorted([parent, button]))
        # 删除菜单时同时删除角色与菜单的关联
        self.assertEqual(self.call("DELETE", "/system/menu/delete", id=button), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-role-menus", roleId=role_id)["data"], [parent])
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=role_id), ok(True))
        self.assertEqual(role_menus(role_id), [])

    def test_role_and_user_role(self):
        body = {"name": "角色" + self.suffix, "code": "role_" + self.suffix, "sort": 1, "status": 0}
        role_id = self.call("POST", "/system/role/create", body)["data"]
        self.assertEqual(self.call("POST", "/system/role/create", {**body, "name": "x" + self.suffix}),
                         error(1002002002, f"已经存在标识为【role_{self.suffix}】的角色"))
        self.assertEqual(self.call("POST", "/system/role/create", {**body, "code": "super_admin"}),
                         error(1002002005, "标识【super_admin】不能使用"))
        self.assertEqual(self.call("POST", "/system/role/create", {**body, "status": 2}), invalid("状态必须是 [0, 1]"))
        got = self.call("GET", "/system/role/get", id=role_id)["data"]
        self.assertEqual(sorted(got), ["code", "createTime", "dataScope", "dataScopeDeptIds", "id", "name", "remark",
                                       "sort", "status", "type"])
        self.assertEqual((got["type"], got["dataScope"], got["dataScopeDeptIds"]), (2, 1, None))
        # 系统内置角色不能修改
        system_role = run_sql(f"SELECT id FROM system_role WHERE tenant_id = {self.tenant_id} AND type = 1 "
                              "AND deleted = b'0' ORDER BY id LIMIT 1;")
        if system_role:
            self.assertEqual(self.call("PUT", "/system/role/update", {**body, "id": int(system_role[0][0])}),
                             error(1002002003, "不能操作类型为系统内置的角色"))
        # 数据范围：部门编号按 HashSet 顺序写成 JSON 数组；显式 null 不改该列
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [33, 2, 17, 1]}), ok(True))
        self.assertEqual(run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {role_id};"),
                         [["2", "[33,17,1,2]"]])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 3, "dataScopeDeptIds": None}), ok(True))
        self.assertEqual(run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {role_id};"),
                         [["3", "[33,17,1,2]"]])
        self.assertEqual(self.call("GET", "/system/role/get", id=role_id)["data"]["dataScopeDeptIds"], [33, 17, 1, 2])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 6}), invalid("数据范围必须是 [1, 2, 3, 4, 5]"))
        # 用户角色：按差集增删；缺省 roleIds 为空集合
        user_id = create_user(self.tenant_id, "e2er" + self.suffix, "pass1234")
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [role_id]}), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id)["data"], [role_id])
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role", {"userId": user_id}), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id)["data"], [])
        page = self.call("GET", "/system/role/page", pageNo=1, pageSize=10, code="role_" + self.suffix)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [role_id]))
        self.assertIn(role_id, [item["id"] for item in self.call("GET", "/system/role/simple-list")["data"]])
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=role_id), ok(True))
        self.assertEqual(self.call("GET", "/system/role/get", id=role_id), ok(None))


class OperateLogTest(unittest.TestCase):
    maxDiff = None

    def test_role_logs(self):
        root = root_admin()
        tenant_id, suffix = root["tenant_id"], tag()
        name, code = "e2e 角色 " + suffix, "e2e_log_" + suffix
        body = api("POST", "/system/role/create", {"name": name, "code": code, "sort": 1, "status": 0},
                   tenant_id=tenant_id)
        self.assertEqual(body["code"], 0, body)
        role_id = body["data"]
        self.assertEqual(api("POST", "/system/role/create", {"name": name, "code": "x" + code, "sort": 1, "status": 0},
                             tenant_id=tenant_id), error(1002002001, f"已经存在名为【{name}】的角色"))
        renamed = name + "改"
        self.assertEqual(api("PUT", "/system/role/update",
                             {"id": role_id, "name": renamed, "code": code, "sort": 2, "status": 0},
                             tenant_id=tenant_id), ok(True))
        got = api("GET", "/system/role/get", query={"id": role_id}, tenant_id=tenant_id)["data"]
        self.assertEqual((got["name"], got["sort"], got["type"]), (renamed, 2, 2))
        self.assertEqual(api("DELETE", "/system/role/delete", query={"id": role_id}, tenant_id=tenant_id), ok(True))
        user = str(root["user_id"])
        self.assertEqual(operate_logs(tenant_id, "SYSTEM 角色", role_id), [
            ["创建角色", f"创建了角色【{name}】", user],
            ["更新角色", f"更新了角色【{name}】: 【角色名称】从【{name}】修改为【{renamed}】；【显示顺序】从【1】修改为【2】", user],
            ["删除角色", f"删除了角色【{renamed}】", user],
        ])
        # 操作日志分页能按业务编号查到，用户昵称取自本租户用户
        page = api("GET", "/system/operate-log/page", tenant_id=tenant_id,
                   query={"pageNo": 1, "pageSize": 10, "bizId": role_id, "type": "SYSTEM 角色"})["data"]
        self.assertEqual((page["total"], [item["subType"] for item in page["list"]]), (3, ["删除角色", "更新角色", "创建角色"]))
        self.assertTrue(all(item["userName"] for item in page["list"]), page)


class UserTest(unittest.TestCase):
    """用户管理：校验先于权限、两租户隔离、五种数据范围、操作日志、禁用与删除吊销令牌、用户岗位只动本租户。"""
    maxDiff = None

    def test_validation_before_permission_and_two_tenants(self):
        tenant_a, tenant_b = create_tenant("e2e-user-a-" + tag()), create_tenant("e2e-user-b-" + tag())
        _, _, username, password = granted_user(tenant_a, ["system:post:query"])
        token = login_token(tenant_a, username, password)
        self.assertEqual(api("POST", "/system/user/create", {"username": "ab_cd", "nickname": "n", "password": "pass1234"},
                             token, tenant_a), invalid("用户账号由 数字、字母 组成"))
        self.assertEqual(api("POST", "/system/user/create", {"username": "abcd" + tag(), "nickname": "n",
                                                             "password": "pass1234"}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10}), FORBIDDEN)
        self.assertEqual(api("GET", "/system/user/simple-list", token=token, tenant_id=tenant_a)["code"], 0)
        # 两个租户的数据互不可见
        user_b = create_user(tenant_b, "e2eb" + tag(), "pass1234")
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(api("GET", "/system/user/get", query={"id": user_b}, tenant_id=root_tenant), ok(None))
        page = api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 100}, tenant_id=root_tenant)
        self.assertNotIn(int(user_b), [item["id"] for item in page["data"]["list"]])
        self.assertEqual(api("PUT", "/system/user/update-password", {"id": user_b, "password": "pass5678"},
                             tenant_id=root_tenant), error(1002003003, "用户不存在"))
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_b,
                             query={"pageNo": 1, "pageSize": 10}), error(403, "您无权访问该租户的数据"))

    def test_single_field_validation(self):
        root_tenant = root_admin()["tenant_id"]
        cases = (
            ({"username": "ab_cd", "nickname": "n", "password": "pass1234"}, "用户账号由 数字、字母 组成"),
            ({"username": "abcd" + tag(), "nickname": "n"}, "密码不能为空"),
            ({"username": "abcd" + tag(), "nickname": "n", "password": "pass1234", "email": "x"}, "邮箱格式不正确"),
            ({"username": "abcd" + tag(), "nickname": "n", "password": "pass1234", "mobile": "12345"}, "手机号格式不正确"),
            ({"username": "abcd" + tag(), "nickname": "n", "password": "123"}, "密码长度为 4-16 位"),
        )
        for body, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(api("POST", "/system/user/create", body, tenant_id=root_tenant), invalid(msg))
        self.assertEqual(api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 0}, tenant_id=root_tenant),
                         invalid("每页条数最小值为 1"))
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": 1, "status": 2}, tenant_id=root_tenant),
                         invalid("修改状态必须是 [0, 1]"))

    def test_five_data_scopes_on_users(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-uscope-" + suffix)
        dept_a = create_dept(tenant_id, "A" + suffix)
        dept_a1 = create_dept(tenant_id, "A1" + suffix, parent_id=dept_a)
        dept_b = create_dept(tenant_id, "B" + suffix)
        viewer, role_id, username, password = granted_user(tenant_id, ["system:user:query", "system:user:update"])
        set_dept(viewer, dept_a)
        peer = create_user(tenant_id, "e2epeer" + suffix, "pass1234")
        set_dept(peer, dept_a)
        child = create_user(tenant_id, "e2echild" + suffix, "pass1234")
        set_dept(child, dept_a1)
        other = create_user(tenant_id, "e2eother" + suffix, "pass1234")
        set_dept(other, dept_b)
        nodept = create_user(tenant_id, "e2enodept" + suffix, "pass1234")
        token = login_token(tenant_id, username, password)

        def visible():
            users = api("GET", "/system/user/page", token=token, tenant_id=tenant_id, query={"pageNo": 1, "pageSize": 100})
            self.assertEqual(users["code"], 0, users)
            return sorted(item["id"] for item in users["data"]["list"])

        ids = lambda *values: sorted(int(value) for value in values)  # noqa: E731
        cases = (
            (1, "", ids(viewer, peer, child, other, nodept)),
            (2, f"[{dept_b}]", ids(viewer, peer, other)),
            (3, "", ids(viewer, peer)),
            (4, "", ids(viewer, peer, child)),
            (5, "", ids(viewer)),
        )
        for scope, dept_ids, users in cases:
            with self.subTest(scope=scope):
                run_sql(f"UPDATE system_role SET data_scope = {scope}, data_scope_dept_ids = {sql_string(dept_ids)} "
                        f"WHERE id = {role_id};")
                self.assertEqual(visible(), users)
        # 部门筛选包含子部门（仍受数据范围约束）
        run_sql(f"UPDATE system_role SET data_scope = 1, data_scope_dept_ids = '' WHERE id = {role_id};")
        page = api("GET", "/system/user/page", token=token, tenant_id=tenant_id,
                   query={"pageNo": 1, "pageSize": 100, "deptId": dept_a})["data"]
        self.assertEqual(sorted(item["id"] for item in page["list"]), ids(viewer, peer, child))
        # 范围外的用户：查不到、改状态报不存在
        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        self.assertEqual(api("GET", "/system/user/get", token=token, tenant_id=tenant_id, query={"id": other}), ok(None))
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": other, "status": 1}, token, tenant_id),
                         error(1002003003, "用户不存在"))
        self.assertEqual(run_sql(f"SELECT status FROM system_users WHERE id = {other};"), [["0"]])

    def test_user_logs_and_disable_revokes_tokens(self):
        root = root_admin()
        tenant_id, suffix = root["tenant_id"], tag()
        dept_1 = api("POST", "/system/dept/create", {"name": "研发" + suffix, "sort": 1, "status": 0},
                     tenant_id=tenant_id)["data"]
        dept_2 = api("POST", "/system/dept/create", {"name": "测试" + suffix, "sort": 2, "status": 0},
                     tenant_id=tenant_id)["data"]
        username, nickname = "e2elog" + suffix, "日志" + suffix
        body = api("POST", "/system/user/create", {"username": username, "nickname": nickname, "password": "pass1234",
                                                   "deptId": dept_1, "postIds": [], "sex": 1}, tenant_id=tenant_id)
        self.assertEqual(body["code"], 0, body)
        user_id = body["data"]
        self.assertEqual(api("POST", "/system/user/create", {"username": username, "nickname": "n",
                                                             "password": "pass1234"}, tenant_id=tenant_id),
                         error(1002003000, "用户账号已经存在"))

        # 与前端一致：取回详情后整体提交，只改昵称与部门
        detail = api("GET", "/system/user/get", query={"id": user_id}, tenant_id=tenant_id)["data"]
        self.assertEqual((detail["deptId"], detail["deptName"], detail["postIds"]), (dept_1, "研发" + suffix, []))
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "postIds", "email",
                                               "mobile", "sex", "avatar")}
        renamed = nickname + "改"
        update.update(nickname=renamed, deptId=dept_2)
        self.assertEqual(api("PUT", "/system/user/update", update, tenant_id=tenant_id), ok(True))
        self.assertEqual(api("PUT", "/system/user/update-password", {"id": user_id, "password": "pass5678"},
                             tenant_id=tenant_id), ok(True))

        # 停用用户：吊销其全部令牌，令牌立即失效
        token = login_token(tenant_id, username, "pass5678")
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id))["code"], 0)
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": user_id, "status": 1}, tenant_id=tenant_id),
                         ok(True))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id)), UNAUTHORIZED)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM system_oauth2_access_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0';"), [["0"]])
        self.assertEqual(run_sql("SELECT COUNT(*) FROM system_oauth2_refresh_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0';"), [["0"]])
        # 超级管理员不能停用、删除
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": root["user_id"], "status": 1},
                             tenant_id=tenant_id), error(1002003012, "超级管理员或租户管理员账号不能禁用"))
        self.assertEqual(api("DELETE", "/system/user/delete", query={"id": root["user_id"]}, tenant_id=tenant_id),
                         error(1002003013, "超级管理员或租户管理员账号不能删除"))

        self.assertEqual(api("DELETE", "/system/user/delete", query={"id": user_id}, tenant_id=tenant_id), ok(True))
        operator = str(root["user_id"])
        self.assertEqual(operate_logs(tenant_id, "SYSTEM 用户", user_id), [
            ["创建用户", f"创建了用户【{nickname}】", operator],
            ["更新用户", f"更新了用户【{nickname}】: 【部门】从【研发{suffix}】修改为【测试{suffix}】；"
                     f"【用户昵称】从【{nickname}】修改为【{renamed}】", operator],
            ["重置用户密码", f"重置了用户【{renamed}】的密码", operator],
            ["删除用户", f"删除了用户【{renamed}】", operator],
        ])

    def test_idempotent_disable_still_revokes_tokens(self):
        # Java updateById 按匹配行数（不是实际改动行数）判断，状态本来就是禁用时再次禁用也吊销令牌
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        username = "e2eidem" + suffix
        user_id = api("POST", "/system/user/create", {"username": username, "nickname": "幂等" + suffix,
                                                      "password": "pass1234"}, tenant_id=tenant_id)["data"]
        token = login_token(tenant_id, username, "pass1234")
        run_sql(f"UPDATE system_users SET status = 1 WHERE id = {user_id};")
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": user_id, "status": 1}, tenant_id=tenant_id),
                         ok(True))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id)), UNAUTHORIZED)
        self.assertEqual(run_sql("SELECT (SELECT COUNT(*) FROM system_oauth2_access_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0'), "
                                 "(SELECT COUNT(*) FROM system_oauth2_refresh_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0');"), [["0", "0"]])

    def test_profile(self):
        root = root_admin()
        tenant_id, suffix = root["tenant_id"], tag()
        username = "e2eprof" + suffix
        user_id = api("POST", "/system/user/create", {"username": username, "nickname": "个人" + suffix,
                                                      "password": "pass1234"}, tenant_id=tenant_id)["data"]
        token = login_token(tenant_id, username, "pass1234")
        profile = api("GET", "/system/user/profile/get", token=token, tenant_id=tenant_id)["data"]
        self.assertEqual((profile["id"], profile["username"], profile["roles"], profile["dept"], profile["posts"]),
                         (user_id, username, [], None, None))
        self.assertEqual(api("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8x/a.png"}, token, tenant_id),
                         invalid("头像地址格式不正确"))
        self.assertEqual(api("PUT", "/system/user/profile/update", {"avatar": "http://a.com:-2/a.png"}, token, tenant_id),
                         invalid("头像地址格式不正确"))
        self.assertEqual(api("PUT", "/system/user/profile/update", {"nickname": "改" + suffix,
                                                                    "avatar": "http://a.com:8080/a.png"},
                             token, tenant_id), ok(True))
        self.assertEqual(api("PUT", "/system/user/profile/update-password", {"oldPassword": "wrong1",
                                                                             "newPassword": "pass5678"},
                             token, tenant_id), error(1002003005, "用户密码校验失败"))
        self.assertEqual(api("PUT", "/system/user/profile/update-password", {"oldPassword": "pass1234",
                                                                             "newPassword": "pass5678"},
                             token, tenant_id), ok(True))
        login_token(tenant_id, username, "pass5678")
        self.assertEqual(run_sql(f"SELECT nickname, avatar, updater FROM system_users WHERE id = {user_id};"),
                         [["改" + suffix, "http://a.com:8080/a.png", str(user_id)]])

    def test_post_and_user_post(self):
        tenant_id, other, suffix = root_admin()["tenant_id"], create_tenant("e2e-up-" + tag()), tag()
        foreign = run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES "
                          f"('up{suffix}', '跨租户岗位{suffix}', 0, 0, {other}); SELECT LAST_INSERT_ID();")[-1][0]
        own = api("POST", "/system/post/create", {"name": "本租户岗位" + suffix, "code": "up" + suffix, "sort": 0,
                                                  "status": 0}, tenant_id=tenant_id)["data"]
        # 用户岗位：别的租户的岗位不能分配；更新、删除用户只动本租户的 system_user_post
        user = {"username": "e2etwo" + suffix, "nickname": "n", "password": "pass1234", "postIds": [int(foreign)]}
        self.assertEqual(api("POST", "/system/user/create", user, tenant_id=tenant_id), error(1002005000, "当前岗位不存在"))
        user_id = api("POST", "/system/user/create", {**user, "postIds": [own]}, tenant_id=tenant_id)["data"]
        run_sql(f"INSERT INTO system_user_post (user_id, post_id, tenant_id) VALUES ({user_id}, {foreign}, {other});")

        def user_posts():
            return run_sql(f"SELECT post_id, tenant_id FROM system_user_post WHERE user_id = {user_id} "
                           "AND deleted = b'0' ORDER BY id;")

        self.assertEqual(user_posts(), [[str(own), str(tenant_id)], [str(foreign), str(other)]])
        detail = api("GET", "/system/user/get", query={"id": user_id}, tenant_id=tenant_id)["data"]
        self.assertEqual(detail["postIds"], [own])
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "email", "mobile",
                                               "sex", "avatar")}
        self.assertEqual(api("PUT", "/system/user/update", {**update, "postIds": []}, tenant_id=tenant_id), ok(True))
        self.assertEqual(user_posts(), [[str(foreign), str(other)]])
        self.assertEqual(api("DELETE", "/system/user/delete", query={"id": user_id}, tenant_id=tenant_id), ok(True))
        self.assertEqual(user_posts(), [[str(foreign), str(other)]])

    def test_null_and_empty_lists(self):
        tenant_id, suffix = root_admin()["tenant_id"], tag()
        username = "e2enull" + suffix
        user = {"username": username, "nickname": "n", "password": "pass1234", "postIds": [None]}
        # 岗位含 null：Java validatePostList 先遍历到 null，报岗位不存在，不写库
        self.assertEqual(api("POST", "/system/user/create", user, tenant_id=tenant_id), error(1002005000, "当前岗位不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
        # 批量删除含 null：Java 清理缓存时键为 null，整体回滚
        user_id = create_user(tenant_id, "e2end" + suffix, "pass1234")
        self.assertEqual(api("DELETE", "/system/user/delete-list", query={"ids": f"{user_id},,"}, tenant_id=tenant_id),
                         SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 1)
        # 空集合：批删成功不写库；列表为空
        self.assertEqual(api("DELETE", "/system/user/delete-list", query={"ids": ""}, tenant_id=tenant_id), ok(True))
        self.assertEqual(api("GET", "/system/user/list", query={"ids": ""}, tenant_id=tenant_id), ok([]))
        self.assertEqual(api("GET", "/system/user/list", query={"ids": f"{user_id},"}, tenant_id=tenant_id)["data"][0]["id"],
                         int(user_id))
        self.assertEqual(api("DELETE", "/system/user/delete-list", query={"ids": user_id}, tenant_id=tenant_id), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 0)
        # 昵称为空白返回空列表
        self.assertEqual(api("GET", "/system/user/list-by-nickname", query={"nickname": " "}, tenant_id=tenant_id), ok([]))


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
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", ids=foreign), ok(True))
        # 同名部门只在本租户内判重
        own = self.call("POST", "/system/dept/create", {"name": name, "sort": 1, "status": 0})
        self.assertEqual(own["code"], 0, own)
        self.assertEqual([item["id"] for item in self.call("GET", "/system/dept/list", name=name)["data"]], [own["data"]])
        self.assertEqual(run_sql(f"SELECT name, deleted + 0 FROM system_dept WHERE id = {foreign};"), [[name, "0"]])

    def test_post(self):
        name, code = "跨租户岗位" + self.suffix, "cross_" + self.suffix
        foreign = run_sql("INSERT INTO system_post (name, code, sort, status, tenant_id) VALUES "
                          f"({sql_string(name)}, {sql_string(code)}, 0, 0, {self.other}); SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(self.call("GET", "/system/post/get", id=foreign), ok(None))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=1, pageSize=10, name=name), ok({"list": [], "total": 0}))
        self.assertNotIn(int(foreign), [item["id"] for item in self.call("GET", "/system/post/simple-list")["data"]])
        self.assertEqual(self.call("PUT", "/system/post/update", {"id": foreign, "name": "改", "code": "c" + self.suffix,
                                                                  "sort": 1, "status": 0}),
                         error(1002005000, "当前岗位不存在"))
        self.assertEqual(self.call("DELETE", "/system/post/delete", id=foreign), error(1002005000, "当前岗位不存在"))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=foreign), ok(True))
        own = self.call("POST", "/system/post/create", {"name": name, "code": code, "sort": 0, "status": 0})
        self.assertEqual(own["code"], 0, own)
        self.assertEqual(run_sql(f"SELECT deleted + 0 FROM system_post WHERE id = {foreign};"), [["0"]])

    def test_dict_shared_across_tenants(self):
        # 字典表是 @TenantIgnore：其它租户的管理员按权限即可看到同一份数据
        dict_type = "e2e_share_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "共享" + self.suffix, "type": dict_type, "status": 0})["data"]
        _, _, username, password = granted_user(self.other, ["system:dict:query"])
        token = login_token(self.other, username, password)
        got = api("GET", "/system/dict-type/get", token=token, tenant_id=self.other, query={"id": type_id})
        self.assertEqual(got["data"]["type"], dict_type)

    def test_role(self):
        name, code = "跨租户角色" + self.suffix, "cross_r_" + self.suffix
        foreign = create_role(self.other, code)
        run_sql(f"UPDATE system_role SET name = {sql_string(name)} WHERE id = {foreign};")
        self.assertEqual(self.call("GET", "/system/role/get", id=foreign), ok(None))
        self.assertEqual(self.call("GET", "/system/role/page", pageNo=1, pageSize=10, code=code), ok({"list": [], "total": 0}))
        self.assertEqual(self.call("PUT", "/system/role/update", {"id": foreign, "name": "改", "code": "c" + self.suffix,
                                                                  "sort": 1, "status": 0}),
                         error(1002002000, "角色不存在"))
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=foreign), error(1002002000, "角色不存在"))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": foreign, "dataScope": 1}), error(1002002000, "角色不存在"))
        # 同名同标识的角色只在本租户内判重
        own = self.call("POST", "/system/role/create", {"name": name, "code": code, "sort": 1, "status": 0})
        self.assertEqual(own["code"], 0, own)
        self.assertEqual(run_sql(f"SELECT deleted + 0 FROM system_role WHERE id = {foreign};"), [["0"]])

    def test_tenant_menu_scope(self):
        # 非系统租户只看得到、只能授权套餐里的菜单
        menu_in = int(create_menu("e2e 套餐内 " + self.suffix, f"e2e:{self.suffix}:in", menu_type=3))
        menu_out = int(create_menu("e2e 套餐外 " + self.suffix, f"e2e:{self.suffix}:out", menu_type=3))
        package_id = run_sql("INSERT INTO system_tenant_package (name, status, menu_ids) VALUES "
                             f"('e2e pkg {self.suffix}', 0, '[{menu_in}]'); SELECT LAST_INSERT_ID();")[-1][0]
        run_sql(f"UPDATE system_tenant SET package_id = {package_id} WHERE id = {self.other};")
        _, _, username, password = granted_user(
            self.other, ["system:menu:query", "system:permission:assign-role-menu"])
        token = login_token(self.other, username, password)
        # 授权给另一个角色（改自己角色的菜单会撤掉自己的权限按钮）
        role_id = create_role(self.other, "e2e_pkg_" + self.suffix)
        listed = api("GET", "/system/menu/list", token=token, tenant_id=self.other, query={"name": self.suffix})["data"]
        self.assertEqual([item["id"] for item in listed], [menu_in])
        self.assertEqual(api("POST", "/system/permission/assign-role-menu", {"roleId": role_id,
                                                                            "menuIds": [menu_in, menu_out]},
                             token=token, tenant_id=self.other), ok(True))
        self.assertEqual(api("GET", "/system/permission/list-role-menus", token=token, tenant_id=self.other,
                             query={"roleId": role_id})["data"], [menu_in])

    def test_operate_log(self):
        def insert_log(tenant_id, biz_id):
            return run_sql("INSERT INTO system_operate_log (user_id, type, sub_type, biz_id, action, tenant_id) VALUES "
                           f"(1, 'e2e 跨租户', '查询', {biz_id}, 'e2e', {tenant_id}); SELECT LAST_INSERT_ID();")[-1][0]

        foreign_biz, own_biz = 9_000_000_000 + secrets.randbelow(10 ** 9), 8_000_000_000 + secrets.randbelow(10 ** 9)
        foreign = insert_log(self.other, foreign_biz)
        own = insert_log(self.tenant_id, own_biz)
        self.assertEqual(self.call("GET", "/system/operate-log/get", id=foreign), ok(None))
        self.assertEqual(self.call("GET", "/system/operate-log/get", id=own)["data"]["bizId"], own_biz)
        self.assertEqual(self.call("GET", "/system/operate-log/page", pageNo=1, pageSize=10, bizId=foreign_biz),
                         ok({"list": [], "total": 0}))
        page = self.call("GET", "/system/operate-log/page", pageNo=1, pageSize=10, bizId=own_biz)["data"]
        self.assertEqual(([item["id"] for item in page["list"]], page["total"]), ([int(own)], 1))


class LoginLogTest(unittest.TestCase):
    """LoginLogController#getLoginLog、getLoginLogPage（LoginLogMapper#selectPage：status 为 true 只看成功、false 只看
    失败，id 倒序）；system_login_log 带租户。"""
    maxDiff = None

    def test_page_get_and_two_tenants(self):
        suffix = tag()
        tenant_b = create_tenant("e2e-loginlog-" + suffix)
        user_b, _, username, password = granted_user(tenant_b, ["system:login-log:query"])
        self.assertEqual(login(username, "wrong-" + password, headers=tenant_headers(tenant_b))["code"], 1002000000)
        token = login_token(tenant_b, username, password)

        def page(token_, tenant_id, **query):
            return api("GET", "/system/login-log/page", token=token_, tenant_id=tenant_id,
                       query={"pageNo": 1, "pageSize": 10, **query})

        body = page(token, tenant_b, username=username)
        self.assertEqual(body["code"], 0, body)
        self.assertEqual([(row["logType"], row["result"]) for row in body["data"]["list"]], [(100, 0), (100, 10)])
        self.assertEqual(list(body["data"]["list"][0]), ["id", "logType", "userId", "userType", "traceId", "username",
                                                         "result", "userIp", "userAgent", "createTime"])
        self.assertEqual(body["data"]["list"][0]["userId"], int(user_b))
        self.assertEqual([row["result"] for row in page(token, tenant_b, username=username, status="true")["data"]["list"]],
                         [0])
        self.assertEqual([row["result"] for row in page(token, tenant_b, username=username, status="false")["data"]["list"]],
                         [10])
        log_id = body["data"]["list"][0]["id"]
        got = api("GET", "/system/login-log/get", token=token, tenant_id=tenant_b, query={"id": log_id})
        self.assertEqual(got, ok(body["data"]["list"][0]))

        # 另一个租户（根管理员所在）看不到租户 B 的登录日志
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(page(None, root_tenant, username=username)["data"], {"list": [], "total": 0})
        self.assertEqual(api("GET", "/system/login-log/get", tenant_id=root_tenant, query={"id": log_id}), ok(None))

        # 参数校验先于权限；无权限 403
        _, _, plain_name, plain_password = granted_user(tenant_b, [])
        plain = login_token(tenant_b, plain_name, plain_password)
        self.assertEqual(page(plain, tenant_b, pageSize=201), invalid("每页条数最大值为 200"))
        self.assertEqual(page(plain, tenant_b, status="maybe")["code"], 400)
        self.assertEqual(page(plain, tenant_b), FORBIDDEN)


def new_package(tenant_id, name, menu_ids, status=0):
    body = api("POST", "/system/tenant-package/create", {"name": name, "status": status, "menuIds": menu_ids},
               tenant_id=tenant_id)
    assert body["code"] == 0, body
    return body["data"]


def tenant_on_package(package_id, name, account_count=100):
    """直接写库建一个使用指定套餐的租户，返回编号字符串。"""
    return run_sql(
        "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) "
        f"VALUES ({sql_string(name)}, 'e2e', 0, '', {package_id}, '2099-01-01 00:00:00', {account_count}); "
        "SELECT LAST_INSERT_ID();")[-1][0]


class TenantAdminTest(unittest.TestCase):
    """TenantServiceImpl#createTenant（@DSTransactional，配额不足整体回滚）、updateTenant、updateTenantRoleMenu，
    TenantPackageServiceImpl 的增删改查。"""
    maxDiff = None

    def test_create_rollback_and_package_propagation(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = create_menu("e2e 套餐 1 " + suffix, f"e2e:{suffix}:one", menu_type=3)
        menu_2 = create_menu("e2e 套餐 2 " + suffix, f"e2e:{suffix}:two", menu_type=3)
        menu_3 = create_menu("e2e 套餐 3 " + suffix, f"e2e:{suffix}:three", menu_type=3)
        package_id = new_package(root_tenant, "e2e 套餐 " + suffix, [int(menu_1), int(menu_2)])
        name, username = "e2e-tenant-" + suffix, "e2eadm" + suffix
        tenant = {"name": name, "contactName": "联系人" + suffix, "status": 0, "websites": [],
                  "packageId": package_id, "expireTime": 4070908800000, "accountCount": 0,
                  "username": username, "password": "pass1234"}

        # 配额为 0：创建管理员失败，租户、角色、用户整体回滚，也不写角色、用户的成功日志
        last_role = count("SELECT COALESCE(MAX(id), 0) FROM system_role;")
        last_log = count("SELECT COALESCE(MAX(id), 0) FROM system_operate_log;")
        self.assertEqual(api("POST", "/system/tenant/create", tenant, tenant_id=root_tenant),
                         error(1002003008, "创建用户失败，原因：超过租户最大租户配额(0)！"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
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
        self.assertEqual(api("DELETE", "/system/tenant-package/delete-list", query={"ids": package_id},
                             tenant_id=root_tenant),
                         error(1002016001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"))
        # 套餐编号 0 的系统租户不能删除、修改（另建一个，不动根管理员所在租户）
        system_tenant = create_tenant("e2e-system-" + suffix)
        self.assertEqual(api("DELETE", "/system/tenant/delete", query={"id": system_tenant}, tenant_id=root_tenant),
                         error(1002015003, "系统租户不能进行修改、删除等操作！"))
        self.assertEqual(api("PUT", "/system/tenant/update", {**tenant, "id": int(system_tenant), "name": "x" + suffix},
                             tenant_id=root_tenant),
                         error(1002015003, "系统租户不能进行修改、删除等操作！"))
        self.assertEqual(api("DELETE", "/system/tenant/delete", query={"id": tenant_id}, tenant_id=root_tenant),
                         ok(True))
        self.assertEqual(api("GET", "/system/tenant/get", query={"id": tenant_id}, tenant_id=root_tenant), ok(None))
        self.assertEqual(api("DELETE", "/system/tenant/delete", query={"id": tenant_id}, tenant_id=root_tenant),
                         error(1002015000, "租户不存在"))

    def test_tenant_fields_update_and_page(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = int(create_menu("e2e 字段 " + suffix, f"e2e:{suffix}:f", menu_type=3))
        package_id = new_package(root_tenant, "e2e 字段套餐 " + suffix, [menu_1])
        name, site = "e2e-fields-" + suffix, f"a{suffix}.e2e.test"
        base = {"name": name, "contactName": "联系人", "contactMobile": "15601691300", "status": 0,
                "websites": [site, f" b{suffix}.e2e.test "], "packageId": package_id,
                "expireTime": "2099-01-02 03:04:05", "accountCount": 9,
                "username": "e2ef" + suffix, "password": "pass1234"}
        tenant_id = api("POST", "/system/tenant/create", base, tenant_id=root_tenant)["data"]
        # 写库：websites 逗号拼接（原样），过期时间按服务时区的本地时间
        self.assertEqual(run_sql(f"SELECT websites, expire_time, contact_mobile FROM system_tenant WHERE id = {tenant_id};"),
                         [[f"{site}, b{suffix}.e2e.test ", "2099-01-02 03:04:05", "15601691300"]])
        got = api("GET", "/system/tenant/get", query={"id": tenant_id}, tenant_id=root_tenant)["data"]
        self.assertEqual(list(got), ["id", "name", "contactName", "contactMobile", "status", "websites", "packageId",
                                     "expireTime", "accountCount", "createTime"])
        self.assertEqual({k: got[k] for k in ("name", "contactName", "status", "websites", "packageId", "accountCount")},
                         {"name": name, "contactName": "联系人", "status": 0,
                          "websites": [site, f"b{suffix}.e2e.test"], "packageId": package_id, "accountCount": 9})
        # 2099-01-02 03:04:05 Asia/Shanghai
        self.assertEqual(got["expireTime"], 4070977445000)

        # 域名重复（另一个租户）；名字重复
        other = {**base, "name": name + "-2", "websites": [site], "username": "e2eg" + suffix}
        self.assertEqual(api("POST", "/system/tenant/create", other, tenant_id=root_tenant),
                         error(1002015005, f"域名为【{site}】的租户已存在"))
        # 创建时账号、密码不能为空
        self.assertEqual(api("POST", "/system/tenant/create", {**other, "websites": None, "username": None},
                             tenant_id=root_tenant), invalid("用户账号、密码不能为空"))
        self.assertEqual(api("POST", "/system/tenant/create", {**other, "websites": None, "username": "ab!"},
                             tenant_id=root_tenant)["code"], 400)

        # 修改：ISO 带偏移的时刻、websites 含 null 写成文本 null、contactMobile 为 null 时保留原值
        update = {**base, "id": tenant_id, "contactMobile": None, "websites": [site, None],
                  "expireTime": "2099-01-01T00:00:00Z", "accountCount": 10, "username": None, "password": None}
        self.assertEqual(api("PUT", "/system/tenant/update", update, tenant_id=root_tenant), ok(True))
        self.assertEqual(run_sql(f"SELECT websites, expire_time, contact_mobile, account_count FROM system_tenant "
                                 f"WHERE id = {tenant_id};"),
                         [[f"{site},null", "2099-01-01 08:00:00", "15601691300", "10"]])
        # 修改时自己的域名不算重复；websites 为 null 时不改
        self.assertEqual(api("PUT", "/system/tenant/update", {**update, "websites": None}, tenant_id=root_tenant),
                         ok(True))
        self.assertEqual(run_sql(f"SELECT websites FROM system_tenant WHERE id = {tenant_id};"), [[f"{site},null"]])
        # 过期时间无法解析：系统异常
        self.assertEqual(api("PUT", "/system/tenant/update", {**update, "expireTime": "明天"}, tenant_id=root_tenant),
                         SYSTEM_ERROR)
        self.assertEqual(api("PUT", "/system/tenant/update", {**update, "expireTime": " "}, tenant_id=root_tenant),
                         invalid("过期时间不能为空"))
        self.assertEqual(api("PUT", "/system/tenant/update", {**update, "id": 987654321}, tenant_id=root_tenant),
                         error(1002015000, "租户不存在"))

        # 分页：按名字模糊、id 倒序；@Valid 的分页参数
        page = api("GET", "/system/tenant/page", query={"pageNo": 1, "pageSize": 10, "name": "e2e-fields-" + suffix},
                   tenant_id=root_tenant)["data"]
        self.assertEqual((page["total"], [row["id"] for row in page["list"]]), (1, [tenant_id]))
        self.assertEqual(api("GET", "/system/tenant/page", query={"pageNo": 0, "pageSize": 10},
                             tenant_id=root_tenant), invalid("页码最小值为 1"))

    def test_package_crud(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = int(create_menu("e2e 套餐增删 1 " + suffix, f"e2e:{suffix}:p1", menu_type=3))
        menu_2 = int(create_menu("e2e 套餐增删 2 " + suffix, f"e2e:{suffix}:p2", menu_type=3))
        name = "e2e 增删套餐 " + suffix
        package_id = new_package(root_tenant, name, [menu_2, menu_1, menu_2])
        got = api("GET", "/system/tenant-package/get", query={"id": package_id}, tenant_id=root_tenant)["data"]
        self.assertEqual(list(got), ["id", "name", "status", "remark", "menuIds", "createTime"])
        self.assertEqual(sorted(got["menuIds"]), sorted([menu_1, menu_2]))
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": name, "status": 0, "menuIds": []},
                             tenant_id=root_tenant), error(1002016003, "已经存在该名字的租户套餐"))
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": "x", "status": 2, "menuIds": []},
                             tenant_id=root_tenant), invalid("状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/tenant-package/create", {"name": "x", "status": 0},
                             tenant_id=root_tenant), invalid("关联的菜单编号不能为空"))

        # 禁用的套餐：精简列表不含，创建租户报禁用
        disabled = new_package(root_tenant, "e2e 禁用套餐 " + suffix, [menu_1], status=1)
        simple = api("GET", "/system/tenant-package/simple-list", tenant_id=root_tenant)["data"]
        self.assertIn({"id": package_id, "name": name}, simple)
        self.assertNotIn(disabled, [row["id"] for row in simple])
        self.assertEqual(api("GET", "/system/tenant-package/get-simple-list", tenant_id=root_tenant)["data"], simple)
        tenant = {"name": "e2e-dis-" + suffix, "contactName": "c", "status": 0, "packageId": disabled,
                  "expireTime": 4070908800000, "accountCount": 5, "username": "e2ed" + suffix, "password": "pass1234"}
        self.assertEqual(api("POST", "/system/tenant/create", tenant, tenant_id=root_tenant),
                         error(1002016002, f"名字为【e2e 禁用套餐 {suffix}】的租户套餐已被禁用"))
        self.assertEqual(api("POST", "/system/tenant/create", {**tenant, "packageId": 987654321}, tenant_id=root_tenant),
                         error(1002016000, "租户套餐不存在"))

        # 修改与分页
        self.assertEqual(api("PUT", "/system/tenant-package/update",
                             {"id": package_id, "name": name, "status": 0, "remark": "备注", "menuIds": [menu_1]},
                             tenant_id=root_tenant), ok(True))
        page = api("GET", "/system/tenant-package/page", query={"pageNo": 1, "pageSize": 10, "remark": "备注",
                                                                "name": suffix}, tenant_id=root_tenant)["data"]
        self.assertEqual([(row["id"], row["menuIds"]) for row in page["list"]], [(package_id, [menu_1])])
        self.assertEqual(api("PUT", "/system/tenant-package/update",
                             {"id": 987654321, "name": name, "status": 0, "menuIds": []}, tenant_id=root_tenant),
                         error(1002016000, "租户套餐不存在"))

        # 删除：单删校验存在，批删不校验
        self.assertEqual(api("DELETE", "/system/tenant-package/delete", query={"id": disabled}, tenant_id=root_tenant),
                         ok(True))
        self.assertEqual(api("DELETE", "/system/tenant-package/delete", query={"id": disabled}, tenant_id=root_tenant),
                         error(1002016000, "租户套餐不存在"))
        self.assertEqual(api("DELETE", "/system/tenant-package/delete-list", query={"ids": f"{package_id},987654321,"},
                             tenant_id=root_tenant), ok(True))
        self.assertEqual(api("GET", "/system/tenant-package/get", query={"id": package_id}, tenant_id=root_tenant),
                         ok(None))

    def test_validation_before_permission(self):
        tenant_id = root_admin()["tenant_id"]
        _, _, username, password = granted_user(tenant_id, [])
        token = login_token(tenant_id, username, password)
        self.assertEqual(api("POST", "/system/tenant/create", {}, token=token, tenant_id=tenant_id),
                         invalid("租户名不能为空"))
        self.assertEqual(api("POST", "/system/tenant-package/create", {"status": 0, "menuIds": []}, token=token,
                             tenant_id=tenant_id), invalid("套餐名不能为空"))
        self.assertEqual(api("DELETE", "/system/tenant/delete", token=token, tenant_id=tenant_id),
                         error(400, "请求参数缺失:id"))
        self.assertEqual(api("GET", "/system/tenant/page", query={"pageNo": 1, "pageSize": 10}, token=token,
                             tenant_id=tenant_id), FORBIDDEN)
        self.assertEqual(api("GET", "/system/tenant-package/get", query={"id": 1}, token=token, tenant_id=tenant_id),
                         FORBIDDEN)
        # 精简列表只要求登录
        self.assertEqual(api("GET", "/system/tenant-package/simple-list", token=token, tenant_id=tenant_id)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/system/tenant-package/simple-list",
                                 headers=tenant_headers(tenant_id)), UNAUTHORIZED)


class PackageConsistencyTest(unittest.TestCase):
    """套餐缩减与角色菜单分配并发（与 Go 相同的增强：分配在事务里对租户行、套餐行加共享锁后过滤，套餐更新先锁套餐行、
    READ_COMMITTED）。另一个 MySQL 会话在事务里持锁数秒，模拟正在进行的套餐改动或角色菜单分配。"""
    maxDiff = None

    @staticmethod
    def hold(sql):
        """在后台会话执行（含 DO SLEEP(3) 的）事务，DO SLEEP 之前的语句已持有行锁；返回的 HeldLock 在被测请求等上这把锁后
        放行后台事务，join() 断言确实等过（见 e2e_support.hold_transaction）。"""
        return hold_transaction(sql)

    def test_assign_and_shrink_serialize(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = int(create_menu("e2e 并发 1 " + suffix, f"e2e:{suffix}:c1", menu_type=3))
        menu_2 = int(create_menu("e2e 并发 2 " + suffix, f"e2e:{suffix}:c2", menu_type=3))
        package_name = "e2e 并发套餐 " + suffix
        package_id = new_package(root_tenant, package_name, [menu_1, menu_2])
        tenant_id = tenant_on_package(package_id, "e2e-并发-" + suffix)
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
        old_id = new_package(root_tenant, old_name, [menu_1, menu_2])
        new_id = new_package(root_tenant, new_name, [menu_3])
        self.assertLess(old_id, new_id)

        def tenant_on(package_id, name):
            tenant_id = tenant_on_package(package_id, name)
            admin_role = create_role(tenant_id, "tenant_admin", name="租户管理员")
            for menu in (menu_1, menu_2):
                grant_menu(admin_role, menu, tenant_id)
            return tenant_id, admin_role

        def switch(tenant_id, name, package_id):
            return api("PUT", "/system/tenant/update",
                       {"id": int(tenant_id), "name": name, "contactName": "e2e", "status": 0, "websites": [],
                        "packageId": package_id, "expireTime": 4070908800000, "accountCount": 100},
                       tenant_id=root_tenant)

        # 1. 原套餐加菜单先持有套餐行写锁：换套餐等它提交，再整体换成新套餐的菜单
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


class WireTest(unittest.TestCase):
    """@RequestParam 集合的边界与转换文案（Spring 6.2.19 实测）。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, **query):
        return api(method, path, body, token=token, tenant_id=self.tenant_id, query=query or None)

    def test_null_members_in_json_sets(self):
        # 用户角色含 null：Java 插入 role_id 为 NULL 失败，整体回滚；原有角色不变
        user_id = create_user(self.tenant_id, "e2enull" + self.suffix, "pass1234")
        role_id = int(create_role(self.tenant_id, "e2e_nr_" + self.suffix))
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [role_id]}), ok(True))
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [None, ""]}), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT role_id FROM system_user_role WHERE user_id = {user_id} AND deleted = b'0';"),
                         [[str(role_id)]])

        # 角色菜单含 null：Java 按租户菜单 removeIf 时去掉；显式 null 在 removeIf 上 NPE
        menu_id = int(create_menu("e2e null " + self.suffix, f"e2e:{self.suffix}:null", menu_type=3))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [None, menu_id]}), ok(True))
        self.assertEqual(role_menus(role_id), [menu_id])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": None}), SYSTEM_ERROR)
        self.assertEqual(role_menus(role_id), [menu_id])

        # 数据权限部门含 null：先校验角色（系统内置角色报 1002002003，与 Java 相同）；自定义角色上 Java 会把 null 存进
        # JSON 列，这里不保存 null 成员，按系统异常拒绝且不改库
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [None]}),
                         error(1002002003, "不能操作类型为系统内置的角色"))
        custom = self.call("POST", "/system/role/create", {"name": "空范围" + self.suffix, "code": "e2e_ns_" + self.suffix,
                                                            "sort": 1, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": custom, "dataScope": 2, "dataScopeDeptIds": [None]}), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {custom};"),
                         [["1", ""]])

        # 套餐菜单含 null：Java 会把 null 存进 JSON 列，这里与 Go 一样不保存 null 成员，按系统异常拒绝且不写库
        name = "e2e null " + self.suffix
        self.assertEqual(self.call("POST", "/system/tenant-package/create",
                                   {"name": name, "status": 0, "menuIds": [None]}), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant_package WHERE name = {sql_string(name)};"), 0)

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

        # 角色：按顺序校验到 null 报不存在
        role_id = self.call("POST", "/system/role/create", {"name": "空删角色" + self.suffix,
                                                             "code": "e2e_nd_" + self.suffix, "sort": 1,
                                                             "status": 0})["data"]
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=f"{role_id},,"),
                         error(1002002000, "角色不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE id = {role_id} AND deleted = b'0';"), 1)
        # 租户：同样按顺序校验到 null 报不存在
        self.assertEqual(self.call("DELETE", "/system/tenant/delete-list", ids=","), error(1002015000, "租户不存在"))

        # 菜单：Java 清理缓存时键为 null，整体回滚
        menu_id = create_menu("e2e nd " + self.suffix, f"e2e:{self.suffix}:nd", menu_type=3)
        self.assertEqual(self.call("DELETE", "/system/menu/delete-list", ids=f"{menu_id},"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_menu WHERE id = {menu_id} AND deleted = b'0';"), 1)

    def test_empty_request_param_lists(self):
        """单个 `ids=` 是空集合：只走 deleteByIds 的批删不写入也成功，先 selectByIds 的字典类型批删生成 IN () 报系统异常。"""
        post_id = self.call("POST", "/system/post/create", {"name": "空集 " + self.suffix, "code": "ne" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        for path in ("/system/post/delete-list", "/system/dept/delete-list", "/system/role/delete-list",
                     "/system/menu/delete-list", "/system/dict-data/delete-list", "/system/tenant/delete-list",
                     "/system/tenant-package/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(self.call("DELETE", path, ids=""), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete-list", ids=""), SYSTEM_ERROR)
        # 受限数据权限：空集合不校验范围（validateDeptListDataScope 对空集合直接返回）
        _, _, username, password = granted_user(self.tenant_id, ["system:dept:delete"], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", token=token, ids=""), ok(True))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list"), error(400, "请求参数缺失:ids"))

    def test_request_param_positions(self):
        # 查询串、表单体与 `ids[]` 回退都能取到 @RequestParam；JSON 体不算参数
        post_id = self.call("POST", "/system/post/create", {"name": "位置 " + self.suffix, "code": "pos" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        self.assertEqual(self.call("GET", "/system/post/get", **{"id": post_id})["data"]["id"], post_id)
        headers = {**bearer(root_token(), self.tenant_id), "Content-Type": "application/x-www-form-urlencoded"}
        form = request("POST", "/admin-api/system/post/delete-list", headers=headers, data=f"ids={post_id}".encode())
        self.assertEqual(form["code"], 405, form)
        self.assertEqual(request("DELETE", f"/admin-api/system/post/delete-list?ids[]={post_id}",
                                 headers=bearer(root_token(), self.tenant_id)), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 0)
        self.assertEqual(self.call("DELETE", "/system/post/delete", {"id": post_id}), error(400, "请求参数缺失:id"))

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
        self.assertEqual(self.call("GET", "/system/dept/list", status="x"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' "
            "for property 'status'; For input string: \"x\""))

    def test_post_page_without_text(self):
        # 纯空白的模糊条件不加筛选（StringUtils.hasText）
        total = count(f"SELECT COUNT(*) FROM system_post WHERE tenant_id = {self.tenant_id} AND deleted = b'0';")
        self.assertEqual(self.call("GET", "/system/post/page", name=" \t", pageSize="100")["data"]["total"], total)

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


if __name__ == "__main__":
    unittest.main()
