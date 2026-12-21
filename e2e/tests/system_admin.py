"""System 管理端纵链的 HTTP E2E（主实例）：两个租户与权限、参数校验先于权限、五种数据范围、操作日志、
停用用户吊销令牌、创建租户的整体回滚与套餐变更传播，以及部门、岗位、字典、菜单、角色的增删改查。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- PermissionServiceImpl#getDeptDataPermission、DeptDataPermissionRule（用户表按 dept_id 与 id，部门表按 id，
  都不满足时 null = null）、DeptServiceImpl#validateDeptListDataScope
- LogRecordConstants 的模板，mzt-biz-log 3.0.6 的差异格式（字段按属性名排序，「；」分隔）
- AdminUserServiceImpl#updateUserStatus（禁用后 removeAdminUserTokens）、validateUserNotAdmin
- TenantServiceImpl#createTenant（@DSTransactional，配额不足整体回滚）、TenantPackageServiceImpl#updateTenantPackage
  → TenantServiceImpl#updateTenantRoleMenu（租户管理员换成套餐菜单，其它角色取交集）
- ErrorCodeConstants 的业务码与文案；Spring MVC 在 @PreAuthorize 之前完成参数绑定与 @Valid 校验
"""

import secrets
import time
import urllib.parse

from e2e_support import (create_menu, create_role, create_tenant, create_user, grant_menu, grant_role,
                         request, root_admin, run_sql, sql_string)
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


_ROOT_SESSION = None


def root_token():
    global _ROOT_SESSION
    # 长轮次提前一分钟换登录会话，业务请求遇到 401 仍直接失败。
    if _ROOT_SESSION is None or _ROOT_SESSION["expiresTime"] <= time.time() * 1000 + 60_000:
        body = login()
        assert body["code"] == 0, body
        _ROOT_SESSION = body["data"]
    return _ROOT_SESSION["accessToken"]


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


class OperateLogCases:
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
        body = login(username, "pass1234", headers=tenant_headers(tenant_id))
        self.assertEqual(body["code"], 0, body)
        token = body["data"]["accessToken"]
        # 模拟令牌在禁用提交前已经签发：库里先置为禁用、令牌仍有效
        run_sql(f"UPDATE system_users SET status = 1 WHERE id = {user_id};")
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": user_id, "status": 1}, tenant_id=tenant_id),
                         ok(True))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id)), UNAUTHORIZED)
        self.assertEqual(run_sql("SELECT (SELECT COUNT(*) FROM system_oauth2_access_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0'), "
                                 "(SELECT COUNT(*) FROM system_oauth2_refresh_token "
                                 f"WHERE user_id = {user_id} AND deleted = b'0');"), [["0", "0"]])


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


class TenantAdminCases:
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


class CrudCases:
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
        # 逻辑删除补 updater（MyBatis-Plus deleteById 的 updateFill）
        self.assertEqual(run_sql(f"SELECT updater, deleted + 0 FROM system_dept WHERE id = {parent};"),
                         [[str(root_admin()["user_id"]), "1"]])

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


class MenuCrudCases(CrudCases):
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


class TwoTenantCases:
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


class TwoTenantLogCases(TwoTenantCases):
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


class WireCases:
    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, **query):
        return api(method, path, body, token=token, tenant_id=self.tenant_id, query=query or None)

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


class CollectionWireCases(WireCases):
    def test_null_members_in_json_sets(self):
        username = "e2enull" + self.suffix
        user = {"username": username, "nickname": "n", "password": "pass1234", "postIds": [None]}
        # 岗位含 null：Java validatePostList 先遍历到 null，报岗位不存在，不写库
        self.assertEqual(self.call("POST", "/system/user/create", user), error(1002005000, "当前岗位不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
        user_id = self.call("POST", "/system/user/create", {**user, "postIds": []})["data"]

        # 用户角色含 null：Java 插入 role_id 为 NULL 失败，整体回滚；原有角色不变
        role_id = int(create_role(self.tenant_id, "e2e_nr_" + self.suffix))
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [role_id]}), ok(True))
        self.assertEqual(self.call("POST", "/system/permission/assign-user-role",
                                   {"userId": user_id, "roleIds": [None, ""]}), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT role_id FROM system_user_role WHERE user_id = {user_id} AND deleted = b'0';"),
                         [[str(role_id)]])

        # 角色菜单含 null：Java 按租户菜单 removeIf 时去掉
        menu_id = int(create_menu("e2e null " + self.suffix, f"e2e:{self.suffix}:null", menu_type=3))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [None, menu_id]}), ok(True))
        self.assertEqual(role_menus(role_id), [menu_id])

        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": None}), SYSTEM_ERROR)
        self.assertEqual(role_menus(role_id), [menu_id])

        # 先校验角色类型。内置角色不能修改，自定义角色的集合交给 JacksonTypeHandler 原样保存。
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [None]}),
                         error(1002002003, "不能操作类型为系统内置的角色"))
        custom = self.call("POST", "/system/role/create", {"name": "空范围" + self.suffix, "code": "e2e_ns_" + self.suffix,
                                                            "sort": 1, "status": 0})["data"]
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": custom, "dataScope": 2, "dataScopeDeptIds": [None]}), ok(True))
        self.assertEqual(run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {custom};"),
                         [["2", "[null]"]])

    def test_package_null_menu(self):
        result = self.call("POST", "/system/tenant-package/create",
                           {"name": "e2e null " + self.suffix, "status": 0, "menuIds": [None]})
        self.assertEqual(result["code"], 0, result)
        self.assertEqual(run_sql(f"SELECT menu_ids FROM system_tenant_package WHERE id = {result['data']};"),
                         [["[null]"]])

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

        # 角色、租户：按顺序校验到 null 报不存在
        role_id = self.call("POST", "/system/role/create", {"name": "空删角色" + self.suffix,
                                                             "code": "e2e_nd_" + self.suffix, "sort": 1,
                                                             "status": 0})["data"]
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=f"{role_id},,"),
                         error(1002002000, "角色不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE id = {role_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/tenant/delete-list", ids=","), error(1002015000, "租户不存在"))

        # 菜单、用户：Java 清理缓存时键为 null，整体回滚
        menu_id = create_menu("e2e nd " + self.suffix, f"e2e:{self.suffix}:nd", menu_type=3)
        self.assertEqual(self.call("DELETE", "/system/menu/delete-list", ids=f"{menu_id},"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_menu WHERE id = {menu_id} AND deleted = b'0';"), 1)
        user_id = create_user(self.tenant_id, "e2end" + self.suffix, "pass1234")
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=f"{user_id},,"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 1)

        # 岗位：null 匹配不到行
        post_id = self.call("POST", "/system/post/create", {"name": "空岗 " + self.suffix, "code": "nd" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=f",{post_id}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 0)

    def test_empty_request_param_lists(self):
        """单个 `ids=` 是空集合（Spring StringToCollectionConverter）：只走 deleteByIds 的批删不写入也成功，
        先 selectByIds 的字典类型批删生成 IN () 报系统异常；缺参与 `ids=,`（null 成员）仍各按原分支。"""
        post_id = self.call("POST", "/system/post/create", {"name": "空集 " + self.suffix, "code": "ne" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        for path in ("/system/post/delete-list", "/system/dept/delete-list", "/system/role/delete-list",
                     "/system/menu/delete-list", "/system/user/delete-list", "/system/tenant/delete-list",
                     "/system/tenant-package/delete-list", "/system/dict-data/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(self.call("DELETE", path, ids=""), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("GET", "/system/user/list", ids=""), ok([]))
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete-list", ids=""), SYSTEM_ERROR)
        # 受限数据权限：空集合不校验范围（validateDeptListDataScope 对空集合直接返回）
        _, _, username, password = granted_user(self.tenant_id, ["system:dept:delete"], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", token=token, ids=""), ok(True))
        self.assertEqual(self.call("DELETE", "/system/tenant/delete-list", ids=","), error(1002015000, "租户不存在"))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list"), error(400, "请求参数缺失:ids"))
