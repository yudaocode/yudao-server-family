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

import re
import secrets
import threading
import time
import unittest
import urllib.parse

from e2e_support import (RowLock, create_menu, create_role, create_tenant, create_user, grant_menu, grant_role,
                         is_postgres, lock_key, request, root_admin, run_sql, sql_string, wait_blocked_update)
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, login, tenant_headers

FORBIDDEN = {"code": 403, "msg": "没有该操作权限", "data": None}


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


class PermissionAndValidationTest(unittest.TestCase):
    maxDiff = None

    def test_validation_before_permission_and_two_tenants(self):
        tenant_a, tenant_b = create_tenant("e2e-admin-a-" + tag()), create_tenant("e2e-admin-b-" + tag())
        _, _, username, password = granted_user(tenant_a, ["system:post:query"])
        token = login_token(tenant_a, username, password)
        role = {"name": "e2e", "code": "e2e_" + tag(), "sort": 1, "status": 5}
        # 没有 system:role:create：参数校验失败先返回 400，参数合法才轮到 403
        self.assertEqual(api("POST", "/system/role/create", role, token, tenant_a), invalid("状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/role/create", {**role, "status": 0}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10}), FORBIDDEN)
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10})["code"], 0)
        # 只需登录的接口
        self.assertEqual(api("GET", "/system/user/simple-list", token=token, tenant_id=tenant_a)["code"], 0)

        # 两个租户的数据互不可见
        user_b = create_user(tenant_b, "e2eb" + tag(), "pass1234")
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(api("GET", "/system/user/get", query={"id": user_b}, tenant_id=root_tenant), ok(None))
        page = api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 100}, tenant_id=root_tenant)
        self.assertNotIn(int(user_b), [item["id"] for item in page["data"]["list"]])
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_b,
                             query={"pageNo": 1, "pageSize": 10}), error(403, "您无权访问该租户的数据"))

    def test_single_field_validation(self):
        root_tenant = root_admin()["tenant_id"]
        cases = (
            ({"username": "ab_cd", "nickname": "n", "password": "pass1234"}, "用户账号由 数字、字母 组成"),
            ({"username": "abcd" + tag(), "nickname": "n"}, "密码不能为空"),
            ({"username": "abcd" + tag(), "nickname": "n", "password": "pass1234", "email": "x"}, "邮箱格式不正确"),
            ({"username": "abcd" + tag(), "nickname": "n", "password": "123"}, "密码长度为 4-16 位"),
        )
        for body, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(api("POST", "/system/user/create", body, tenant_id=root_tenant), invalid(msg))
        self.assertEqual(api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 0}, tenant_id=root_tenant),
                         invalid("每页条数最小值为 1"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": " ", "sort": 1, "status": 0},
                             tenant_id=root_tenant), invalid("部门名称不能为空"))


class DataScopeTest(unittest.TestCase):
    maxDiff = None

    def test_five_data_scopes(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-scope-" + suffix)
        dept_a = create_dept(tenant_id, "A" + suffix)
        dept_a1 = create_dept(tenant_id, "A1" + suffix, parent_id=dept_a)
        dept_b = create_dept(tenant_id, "B" + suffix)
        viewer, role_id, username, password = granted_user(
            tenant_id, ["system:user:query", "system:dept:query", "system:dept:delete"])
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
            users = api("GET", "/system/user/page", token=token, tenant_id=tenant_id,
                        query={"pageNo": 1, "pageSize": 100})
            depts = api("GET", "/system/dept/list", token=token, tenant_id=tenant_id)
            self.assertEqual((users["code"], depts["code"]), (0, 0), (users, depts))
            return (sorted(item["id"] for item in users["data"]["list"]),
                    sorted(item["id"] for item in depts["data"]))

        ids = lambda *values: sorted(int(value) for value in values)  # noqa: E731
        cases = (
            (1, "", ids(viewer, peer, child, other, nodept), ids(dept_a, dept_a1, dept_b)),
            # 自定义部门同时包含自己所在部门
            (2, f"[{dept_b}]", ids(viewer, peer, other), ids(dept_a, dept_b)),
            (3, "", ids(viewer, peer), ids(dept_a)),
            (4, "", ids(viewer, peer, child), ids(dept_a, dept_a1)),
            # 仅本人：部门表没有用户列，看不到任何部门
            (5, "", ids(viewer), []),
        )
        for scope, dept_ids, users, depts in cases:
            with self.subTest(scope=scope):
                # 数据权限不缓存，改库立即生效
                run_sql(f"UPDATE system_role SET data_scope = {scope}, data_scope_dept_ids = {sql_string(dept_ids)} "
                        f"WHERE id = {role_id};")
                self.assertEqual(visible(), (users, depts))

        # 批量删除部门先校验每个部门都在数据范围内，避免「部分成功」
        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_dept WHERE id = {dept_b};"), [["0"]])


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


class TenantAdminTest(unittest.TestCase):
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


class HeldSession:
    """后台会话执行一段「先加锁、再 DO SLEEP(n)、之后提交」的事务，供主测试在它持锁期间发请求。

    - 只认这一个会话：把事务里唯一的 DO SLEEP(n) 改成带本次随机尾数的 DO SLEEP(n.000xxxxxx)（多睡不到 1 毫秒），
      按这条语句查 PROCESSLIST / pg_stat_activity；同库其它事务的 SLEEP（包括用例自己挡锁的会话）语句不同，不会被认作目标。
      看到它在执行，说明前面的加锁语句都已成功（mysql 批处理与 psql ON_ERROR_STOP 遇错即停）；
    - 后台 run_sql 的异常在主线程里由 wait_locked 或 join 重新抛出，不会被当成「已经提交」。
    """

    def __init__(self, sql):
        sleeps = re.findall(r"DO SLEEP\((\d+)\)", sql)
        if len(sleeps) != 1:
            raise ValueError("事务里要有且只有一条 DO SLEEP(整数秒)：" + sql)
        self.statement = f"DO SLEEP({sleeps[0]}.000{secrets.randbelow(10 ** 6):06d})"
        self.sql = sql.replace(f"DO SLEEP({sleeps[0]})", self.statement)
        self.rows, self.error = None, None
        self.thread = threading.Thread(target=self._run)
        self.thread.start()

    def _run(self):
        try:
            self.rows = run_sql(self.sql)
        except BaseException as error:  # 交给主线程重新抛出
            self.error = error

    def sleeping(self):
        """目标会话此刻是否正在执行它的 SLEEP。"""
        if is_postgres():
            seconds = self.statement[len("DO SLEEP("):-1]
            probe = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
                     f"AND query LIKE '%pg_sleep({seconds})%';")
        else:
            probe = ("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                     f"AND INFO LIKE '%{self.statement}%';")
        return run_sql(probe, rewrite=False)[-1][0] != "0"

    def wait_locked(self, timeout=60):
        """看到目标会话进入 SLEEP（已持锁）返回 True；没看到它就已正常结束（事务已提交）返回 False；后台出错时抛出该异常。"""
        deadline = time.monotonic() + timeout
        while True:
            if not self.thread.is_alive():
                self.join()
                return False
            if self.sleeping():
                return True
            if time.monotonic() > deadline:
                raise AssertionError(f"后台会话 {timeout} 秒内没有持锁")
            time.sleep(0.05)

    def join(self, timeout=90):
        """等后台会话结束，返回结果行；后台出错时抛出该异常。"""
        self.thread.join(timeout)
        if self.thread.is_alive():
            raise AssertionError(f"后台会话 {timeout} 秒内没有结束")
        if self.error is not None:
            raise self.error
        return self.rows


class GatedSession(HeldSession):
    """后台事务先执行 before（加锁、写入），停在闸门处，直到 open 才执行 after 并提交：主测试在这期间发出被测请求、
    观察到它在等锁之后再放行，证明请求与持锁事务确实重叠，而不是先后到达。

    - 闸门是另一个会话持有的命名锁（e2e_support.RowLock，只持这把锁，50 秒后自行退出）；事务在 before 之后用阻塞的
      GET_LOCK 等它（PostgreSQL 为事务级 advisory 锁，lock_timeout 60 秒），open 即 KILL 闸门会话。没有 open 时至多
      等 50 秒，之后照常执行 after 并提交（用例此时已失败）。
    - wait_at_gate：按本次随机的锁名只认这个会话，看到它在等闸门（MySQL 的 State 为 User lock，PostgreSQL 在等
      advisory 锁）说明 before 都已成功，并记下它的连接编号 connection（持锁方，供 wait_blocked_update 的 holder
      关联等待者）；它在此之前结束（before 出错）时抛出该异常。sleeping 为假即闸门已放开（open 或 50 秒到期）。
    - join 同 HeldSession，后台异常在主线程抛出；close 供 addCleanup 兜底：放行并等事务结束，不留会话。
    """

    def __init__(self, before, after=None):
        self.gate = RowLock(None, None, lock_sql="SELECT 1")
        self.statement = f"DO GET_LOCK('{self.gate.name}', 60)"
        self.sql = f"BEGIN; {before}; {self.statement}; " + (f"{after}; " if after else "") + "COMMIT;"
        self.rows, self.error, self.connection = None, None, None
        self.thread = threading.Thread(target=self._run)
        self.thread.start()

    def waiters(self):
        """此刻在等闸门的会话的连接编号。"""
        if is_postgres():
            probe = ("SELECT pid FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
                     "AND wait_event_type = 'Lock' AND wait_event = 'advisory' "
                     f"AND query LIKE '%pg_advisory_xact_lock(0, {lock_key(self.gate.name)})%';")
        else:
            probe = ("SELECT ID FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                     f"AND STATE = 'User lock' AND INFO LIKE '%GET_LOCK(%{self.gate.name}%';")
        return [int(row[0]) for row in run_sql(probe, rewrite=False) if row and row[0]]

    def sleeping(self):
        """事务此刻是否在等闸门（wait_at_gate 之后要求仍是记下的那个连接）。"""
        waiters = self.waiters()
        return self.connection in waiters if self.connection is not None else bool(waiters)

    def wait_at_gate(self, timeout=60):
        if not self.wait_locked(timeout):
            raise AssertionError("持锁事务没有停在闸门处就已结束")
        waiters = self.waiters()
        if len(waiters) != 1:
            raise AssertionError(f"在等闸门的会话应恰好一个：{waiters}")
        self.connection = waiters[0]

    def open(self):
        self.gate.release()

    def close(self):
        self.gate.release()
        self.thread.join(timeout=90)


class PackageConsistencyTest(unittest.TestCase):
    """套餐缩减与角色菜单分配并发（Go 增强：分配在事务里对租户行、套餐行加共享锁后过滤，套餐更新先锁套餐行、
    READ_COMMITTED）。另一个会话（MySQL / PostgreSQL）的事务持锁后停在闸门处，模拟正在进行的套餐改动或角色菜单分配；
    被测请求发出后，观察到它阻塞在套餐行的加锁查询上（GatedSession、wait_blocked_update）且尚未返回，才放行该事务
    提交。并发用例以这一观察为前提，没观察到等锁即失败，不会退化成先后到达；先后到达的结果另由
    test_serial_order_same_result 断言。"""
    maxDiff = None

    def hold(self, before, after=None):
        """后台事务执行 before 后停在闸门处，返回 GatedSession；用例结束时兜底放行。"""
        gated = GatedSession(before, after)
        self.addCleanup(gated.close)
        gated.wait_at_gate()
        return gated

    def contend(self, gated, send):
        """持锁事务停在闸门处时在后台发出被测请求：观察到请求的套餐行加锁查询正被这个持锁事务挡住（holder 关联到
        gated.connection，先读的其它未被持锁的套餐行、别的会话的同类语句都不算）、请求尚未返回，且持锁事务仍在等闸门
        （闸门没有到期自行放开），再放行；返回请求结果，请求出错时在主线程抛出该异常。"""
        outcome = {}

        def run():
            try:
                outcome["result"] = send()
            except BaseException as error:  # 交给主线程重新抛出
                outcome["error"] = error

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            wait_blocked_update("system_tenant_package", statement="SELECT", holder=gated.connection)
            self.assertTrue(thread.is_alive(), "请求应在等锁，不应已返回")
            self.assertTrue(gated.sleeping(), "持锁事务应仍停在闸门处")
        except AssertionError as failure:
            if "error" in outcome:
                raise failure from outcome["error"]
            raise
        finally:
            gated.open()
        thread.join(30)
        self.assertFalse(thread.is_alive(), "放行后请求应返回")
        gated.join()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["result"]

    def package_fixture(self):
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

        def assign():
            return api("POST", "/system/permission/assign-role-menu", {"roleId": int(role_id), "menuIds": [menu_1, menu_2]},
                       token=token, tenant_id=tenant_id)

        def update_package(menu_ids):
            return api("PUT", "/system/tenant-package/update", {"id": package_id, "name": package_name, "status": 0,
                                                                "menuIds": menu_ids}, tenant_id=root_tenant)

        return menu_1, menu_2, package_id, tenant_id, role_id, assign, update_package

    def test_assign_and_shrink_serialize(self):
        menu_1, menu_2, package_id, tenant_id, role_id, assign, update_package = self.package_fixture()

        # 1. 套餐缩减先持有套餐行写锁：分配等它提交，按缩减后的菜单过滤
        held = self.hold(f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR UPDATE",
                         f"UPDATE system_tenant_package SET menu_ids = '[{menu_1}]' WHERE id = {package_id}")
        self.assertEqual(self.contend(held, assign), ok(True))
        self.assertEqual(role_menus(role_id), [menu_1])

        # 2. 分配先持有租户行、套餐行共享锁并写入授权：套餐更新等它提交后读到这条授权并按新菜单收回
        self.assertEqual(update_package([menu_1, menu_2]), ok(True))
        held = self.hold(f"SELECT id FROM system_tenant WHERE id = {tenant_id} FOR SHARE; "
                         f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR SHARE; "
                         "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                         f"VALUES ({role_id}, {menu_2}, {tenant_id})")
        self.assertEqual(self.contend(held, lambda: update_package([menu_1])), ok(True))
        self.assertEqual(role_menus(role_id), [menu_1])

    def test_serial_order_same_result(self):
        """先后到达（另一事务已提交后才发请求）时结果与上面的并发顺序相同：并发用例的意义在于等锁的观察，不在终态。"""
        menu_1, menu_2, package_id, tenant_id, role_id, assign, update_package = self.package_fixture()
        run_sql(f"UPDATE system_tenant_package SET menu_ids = '[{menu_1}]' WHERE id = {package_id};")
        self.assertEqual(assign(), ok(True))
        self.assertEqual(role_menus(role_id), [menu_1])
        self.assertEqual(update_package([menu_1, menu_2]), ok(True))
        run_sql(f"INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES ({role_id}, {menu_2}, {tenant_id});")
        self.assertEqual(update_package([menu_1]), ok(True))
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
            return lambda: api("PUT", "/system/tenant/update",
                               {"id": int(tenant_id), "name": name, "contactName": "e2e", "status": 0, "websites": [],
                                "packageId": package_id, "expireTime": 4070908800000, "accountCount": 100},
                               tenant_id=root_tenant)

        # 1. 原套餐加菜单先持有套餐行写锁，按换套餐之前的枚举给该租户管理员写入新菜单：换套餐等它提交，
        #    再整体换成新套餐的菜单（不加原套餐锁时换套餐先提交，迟到的 menu_4 会留在管理员上）
        name = "e2e-换套餐1-" + suffix
        tenant_id, admin_role = tenant_on(old_id, name)
        held = self.hold(f"SELECT id FROM system_tenant_package WHERE id = {old_id} FOR UPDATE; "
                         f"SELECT id FROM system_tenant WHERE package_id = {old_id}",
                         "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                         f"VALUES ({admin_role}, {menu_4}, {tenant_id})")
        self.assertEqual(self.contend(held, switch(tenant_id, name, new_id)), ok(True))
        self.assertEqual(role_menus(admin_role), [menu_3])

        # 2. 换套餐先持有租户行写锁与两个套餐行共享锁：原套餐改菜单等它提交后重新枚举，已不包含该租户
        name = "e2e-换套餐2-" + suffix
        tenant_id, admin_role = tenant_on(old_id, name)
        held = self.hold(f"SELECT id FROM system_tenant WHERE id = {tenant_id} FOR UPDATE; "
                         f"SELECT id FROM system_tenant_package WHERE id IN ({old_id}, {new_id}) ORDER BY id "
                         f"FOR SHARE; UPDATE system_tenant SET package_id = {new_id} WHERE id = {tenant_id}; "
                         f"UPDATE system_role_menu SET deleted = b'1' WHERE role_id = {admin_role}; "
                         "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                         f"VALUES ({admin_role}, {menu_3}, {tenant_id})")
        self.assertEqual(self.contend(held, lambda: api(
            "PUT", "/system/tenant-package/update", {"id": old_id, "name": old_name, "status": 0, "menuIds": [menu_1]},
            tenant_id=root_tenant)), ok(True))
        self.assertEqual(role_menus(admin_role), [menu_3])
        self.assertEqual(run_sql(f"SELECT package_id FROM system_tenant WHERE id = {tenant_id};"), [[str(new_id)]])

        # 3. 原套餐编号更大（先锁新套餐、再锁原套餐）：同样等原套餐的改菜单提交后再换成新套餐（此时为 [menu_1]）
        name = "e2e-换套餐3-" + suffix
        tenant_id, admin_role = tenant_on(new_id, name)
        held = self.hold(f"SELECT id FROM system_tenant_package WHERE id = {new_id} FOR UPDATE; "
                         f"SELECT id FROM system_tenant WHERE package_id = {new_id}",
                         "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) "
                         f"VALUES ({admin_role}, {menu_4}, {tenant_id})")
        self.assertEqual(self.contend(held, switch(tenant_id, name, old_id)), ok(True))
        self.assertEqual(role_menus(admin_role), [menu_1])


class DeptLockCase(unittest.TestCase):
    """持锁夹具用例的公共部分：每个用例锁自己新建的一行部门，用完删除。"""

    def setUp(self):
        self.dept = create_dept(root_admin()["tenant_id"], "e2e 持锁夹具 " + tag())
        self.addCleanup(run_sql, f"DELETE FROM system_dept WHERE id = {self.dept};")
        self.lock = f"SELECT id FROM system_dept WHERE id = {self.dept} FOR UPDATE"

    def row_locked(self):
        """另一个会话 NOWAIT 取这一行的写锁：取不到（MySQL 3572，PostgreSQL 55P03）为 True。"""
        try:
            run_sql(f"BEGIN; {self.lock} NOWAIT; COMMIT;")
        except RuntimeError as error:
            self.assertRegex(str(error), "3572|could not obtain lock")
            return True
        return False

    def sort(self):
        return run_sql(f"SELECT sort FROM system_dept WHERE id = {self.dept};")[-1][0]


class HeldSessionTest(DeptLockCase):
    """HeldSession 夹具本身（本轮专用库上的可控并发）：持锁、正常提交与后台异常三种结果分开，同库另一事务的
    SLEEP 不被认作目标会话。"""

    def test_target_lock_not_confused_with_other_sleep(self):
        # 挡锁的会话先持有这一行再 SLEEP；同库另有一个只 SLEEP、语句与用例写法相同的事务
        decoy = threading.Thread(target=run_sql, args=("BEGIN; DO SLEEP(6); COMMIT;",))
        decoy.start()
        self.addCleanup(decoy.join)
        blocker = HeldSession(f"BEGIN; {self.lock}; DO SLEEP(6); COMMIT;")
        self.assertTrue(blocker.wait_locked())
        target = HeldSession(f"BEGIN; {self.lock}; DO SLEEP(6); UPDATE system_dept SET sort = 7 "
                             f"WHERE id = {self.dept}; COMMIT;")
        # 目标会话要等挡锁会话提交才拿到行锁、才执行到 SLEEP：返回时挡锁会话的 SLEEP 一定已经结束
        self.assertTrue(target.wait_locked())
        self.assertTrue(self.row_locked(), "目标会话进入 SLEEP 时应已持有行锁")
        self.assertFalse(blocker.sleeping(), "等到的是挡锁会话的 SLEEP，不是目标会话")
        self.assertEqual(blocker.join(), [[self.dept]])
        self.assertEqual(target.join(), [[self.dept]])
        self.assertFalse(self.row_locked())
        self.assertEqual(run_sql(f"SELECT sort FROM system_dept WHERE id = {self.dept};"), [["7"]])

    def test_commit_without_lock_observed(self):
        held = HeldSession(f"BEGIN; {self.lock}; DO SLEEP(0); UPDATE system_dept SET sort = 8 "
                           f"WHERE id = {self.dept}; COMMIT;")
        self.assertFalse(held.wait_locked(), "SLEEP 不到 1 毫秒，应在提交之后才被发现结束")
        self.assertEqual(held.join(), [[self.dept]])
        self.assertFalse(self.row_locked())
        self.assertEqual(run_sql(f"SELECT sort FROM system_dept WHERE id = {self.dept};"), [["8"]])

    def test_error_before_lock_raised_by_wait(self):
        held = HeldSession("BEGIN; SELECT id FROM e2e_no_such_table FOR UPDATE; DO SLEEP(3); COMMIT;")
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            held.wait_locked()
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            held.join()

    def test_error_after_lock_raised_by_join(self):
        held = HeldSession(f"BEGIN; {self.lock}; DO SLEEP(3); UPDATE system_dept SET sort = 9 "
                           f"WHERE id = {self.dept}; SELECT id FROM e2e_no_such_table; COMMIT;")
        self.assertTrue(held.wait_locked())
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            held.join()
        # 会话出错退出，事务回滚：锁已释放，sort 未改
        self.assertFalse(self.row_locked())
        self.assertEqual(run_sql(f"SELECT sort FROM system_dept WHERE id = {self.dept};"), [["0"]])


class GatedSessionTest(DeptLockCase):
    """GatedSession 夹具本身：另一个会话的写入观察到在等锁后才放行、按放行顺序生效，不放行时事务停在闸门处不提交；
    没有竞争者时放行即正常提交（串行路径）；闸门前后的后台异常分别由 wait_at_gate、join 在主线程抛出；close 兜底
    放行后不留会话与锁。"""

    def gated(self, before, after=None):
        gated = GatedSession(before, after)
        self.addCleanup(gated.close)
        return gated

    def test_contender_waits_until_open(self):
        gated = self.gated(self.lock, f"UPDATE system_dept SET sort = 7 WHERE id = {self.dept}")
        gated.wait_at_gate()
        contender = HeldSession(f"BEGIN; UPDATE system_dept SET sort = sort * 10 WHERE id = {self.dept}; "
                                "DO SLEEP(0); COMMIT;")
        wait_blocked_update("system_dept")
        time.sleep(1)
        self.assertTrue(contender.thread.is_alive(), "竞争的写入应在等锁")
        self.assertTrue(gated.sleeping(), "没有放行时事务应停在闸门处")
        self.assertEqual(self.sort(), "0", "没有放行时不应提交")
        gated.open()
        self.assertEqual(gated.join(), [[self.dept]])
        contender.join()
        # 竞争者在持锁事务提交之后才执行：7 * 10（先后到达时为 0 * 10 再改成 7）
        self.assertEqual(self.sort(), "70")
        self.assertFalse(self.row_locked())

    def test_open_without_contender_commits(self):
        gated = self.gated(self.lock, f"UPDATE system_dept SET sort = 8 WHERE id = {self.dept}")
        gated.wait_at_gate()
        self.assertTrue(self.row_locked(), "停在闸门处时应持有行锁")
        gated.open()
        self.assertEqual(gated.join(), [[self.dept]])
        self.assertFalse(self.row_locked())
        self.assertEqual(self.sort(), "8")

    def test_error_before_gate_raised_by_wait(self):
        gated = self.gated("SELECT id FROM e2e_no_such_table FOR UPDATE")
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            gated.wait_at_gate()
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            gated.join()

    def test_error_after_gate_raised_by_join(self):
        gated = self.gated(f"{self.lock}; UPDATE system_dept SET sort = 9 WHERE id = {self.dept}",
                           "SELECT id FROM e2e_no_such_table")
        gated.wait_at_gate()
        gated.open()
        with self.assertRaisesRegex(RuntimeError, "e2e_no_such_table"):
            gated.join()
        # 会话出错退出，事务回滚：锁已释放，sort 未改
        self.assertFalse(self.row_locked())
        self.assertEqual(self.sort(), "0")

    def test_close_releases_without_open(self):
        gated = GatedSession(self.lock, f"UPDATE system_dept SET sort = 6 WHERE id = {self.dept}")
        gated.wait_at_gate()
        gated.close()
        self.assertFalse(gated.thread.is_alive())
        self.assertEqual(run_sql(f"SELECT IFNULL(IS_USED_LOCK('{gated.gate.name}'), 0);")[-1], ["0"])
        self.assertFalse(self.row_locked())

    def test_close_after_gate_session_gone(self):
        """闸门会话已自己结束（同 50 秒到期）后再 close：KILL 不存在的连接不影响等事务结束。"""
        gated = GatedSession(self.lock, f"UPDATE system_dept SET sort = 5 WHERE id = {self.dept}")
        gated.wait_at_gate()
        run_sql(f"KILL {gated.gate.connection};")
        gated.gate.thread.join(60)
        self.assertFalse(gated.gate.thread.is_alive())
        gated.close()
        self.assertFalse(gated.thread.is_alive())
        self.assertEqual(gated.join(), [[self.dept]])
        self.assertEqual(self.sort(), "5")
        self.assertFalse(gated.sleeping())

    def test_blocked_probe_bound_to_holder(self):
        """等锁的观察关联持锁方：同表另一个会话挡住的同类写入不算被持锁事务挡住；不传 holder 时会被误认。"""
        other = create_dept(root_admin()["tenant_id"], "e2e 持锁夹具 " + tag())
        self.addCleanup(run_sql, f"DELETE FROM system_dept WHERE id = {other};")
        gated = self.gated(self.lock, f"UPDATE system_dept SET sort = 7 WHERE id = {self.dept}")
        gated.wait_at_gate()
        other_holder = HeldSession(f"BEGIN; SELECT id FROM system_dept WHERE id = {other} FOR UPDATE; DO SLEEP(12); "
                                   "COMMIT;")
        self.assertTrue(other_holder.wait_locked())
        decoy = HeldSession(f"BEGIN; UPDATE system_dept SET sort = 3 WHERE id = {other}; DO SLEEP(0); COMMIT;")
        wait_blocked_update("system_dept")
        with self.assertRaisesRegex(AssertionError, "没有观察到阻塞"):
            wait_blocked_update("system_dept", timeout=2, holder=gated.connection)
        contender = HeldSession(f"BEGIN; UPDATE system_dept SET sort = sort * 10 WHERE id = {self.dept}; "
                                "DO SLEEP(0); COMMIT;")
        wait_blocked_update("system_dept", holder=gated.connection)
        self.assertTrue(gated.sleeping())
        gated.open()
        self.assertEqual(gated.join(), [[self.dept]])
        contender.join()
        self.assertEqual(self.sort(), "70")
        self.assertEqual(other_holder.join(), [[other]])
        decoy.join()
        self.assertEqual(run_sql(f"SELECT sort FROM system_dept WHERE id = {other};"), [["3"]])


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

    def test_menu_and_role_menu(self):
        base = {"type": 1, "sort": 1, "parentId": 0, "path": "/e2e-" + self.suffix, "status": 0}
        parent = self.call("POST", "/system/menu/create", {**base, "name": "目录" + self.suffix})["data"]
        self.assertEqual(self.call("POST", "/system/menu/create", {**base, "name": "目录" + self.suffix}),
                         error(1002001000, "已经存在该名字的菜单"))
        button = self.call("POST", "/system/menu/create",
                           {"name": "按钮" + self.suffix, "permission": f"e2e:{self.suffix}:btn", "type": 3,
                            "sort": 1, "parentId": parent, "status": 0})["data"]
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


SYSTEM_ERROR = {"code": 500, "msg": "系统异常", "data": None}


def count(sql):
    return int(run_sql(sql)[0][0])


class TwoTenantTest(unittest.TestCase):
    """部门、岗位、用户岗位、操作日志按租户隔离：另一个租户的数据在当前租户读不到、改不到，唯一性校验也只在租户内。"""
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

    def test_post_and_user_post(self):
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
        # 同名、同编码的岗位只在本租户内判重
        own = self.call("POST", "/system/post/create", {"name": name, "code": code, "sort": 0, "status": 0})
        self.assertEqual(own["code"], 0, own)
        own = own["data"]

        # 用户岗位：别的租户的岗位不能分配；更新、删除用户只动本租户的 system_user_post
        username = "e2etwo" + self.suffix
        user = {"username": username, "nickname": "n", "password": "pass1234", "postIds": [int(foreign)]}
        self.assertEqual(self.call("POST", "/system/user/create", user), error(1002005000, "当前岗位不存在"))
        user_id = self.call("POST", "/system/user/create", {**user, "postIds": [own]})["data"]
        run_sql(f"INSERT INTO system_user_post (user_id, post_id, tenant_id) VALUES ({user_id}, {foreign}, {self.other});")

        def user_posts():
            return run_sql(f"SELECT post_id, tenant_id FROM system_user_post WHERE user_id = {user_id} "
                           "AND deleted = b'0' ORDER BY id;")

        self.assertEqual(user_posts(), [[str(own), str(self.tenant_id)], [str(foreign), str(self.other)]])
        detail = self.call("GET", "/system/user/get", id=user_id)["data"]
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "email", "mobile",
                                               "sex", "avatar")}
        self.assertEqual(self.call("PUT", "/system/user/update", {**update, "postIds": []}), ok(True))
        self.assertEqual(user_posts(), [[str(foreign), str(self.other)]])
        self.assertEqual(self.call("DELETE", "/system/user/delete", id=user_id), ok(True))
        self.assertEqual(user_posts(), [[str(foreign), str(self.other)]])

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


class WireTest(unittest.TestCase):
    """集合与查询参数的边界：null 成员按各接口的 Java 结果处理（Go 不保存 null 成员时按系统异常拒绝）、
    @RequestParam 转换失败的文案（Spring 6.2.19 实测）、@URL 端口、不校验的角色分页、纯空白模糊查询。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, **query):
        return api(method, path, body, token=token, tenant_id=self.tenant_id, query=query or None)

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

        # 套餐菜单、数据权限部门含 null：Java 会把 null 存进 JSON 列，Go 不保存 null 成员，按系统异常拒绝
        self.assertEqual(self.call("POST", "/system/tenant-package/create",
                                   {"name": "e2e null " + self.suffix, "status": 0, "menuIds": [None]}), SYSTEM_ERROR)
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [None]}), SYSTEM_ERROR)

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

    def test_request_param_mismatch_messages(self):
        prefix = "请求参数类型错误:Method parameter "
        self.assertEqual(self.call("GET", "/system/user/get", id="abc"), error(400, prefix + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"abc\"")))
        self.assertEqual(self.call("GET", "/system/user/get", id="0x1g"), error(400, prefix + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"1g\" under radix 16")))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids="1, x ,2"), error(400, prefix + (
            "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; "
            "For input string: \"1,x,2\"")))

    def test_avatar_url_port(self):
        root = root_admin()
        token = login_token(self.tenant_id, root["username"], root["password"])
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8x/a.png"}, token=token),
                         invalid("头像地址格式不正确"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:-2/a.png"}, token=token),
                         invalid("头像地址格式不正确"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8080/a.png"},
                                   token=token), ok(True))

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
