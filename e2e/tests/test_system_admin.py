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

from e2e_support import (
    RowLock, create_admin, create_menu, create_role, create_tenant, create_user, grant_menu, grant_role, is_postgres, is_sqlserver, request, lock_key,
    env, oceanbase_sessions, postgres_lock_wait, root_admin, run_sql, sql_string, wait_blocked_update,
)

from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, login, tenant_headers
from system_admin import (
    FORBIDDEN, tag, ok, error, invalid, root_token, api, login_token, create_dept, set_dept, operate_logs,
    role_menus, granted_user, SYSTEM_ERROR, count, OperateLogCases, TenantAdminCases, MenuCrudCases,
    TwoTenantLogCases, CollectionWireCases, new_package, tenant_on_package as tenant_on_package,
)

class PermissionAndValidationTest(unittest.TestCase):
    maxDiff = None

    def test_validation_before_permission_and_two_tenants(self):
        tenant_a, tenant_b = create_tenant("e2e-admin-a-" + tag()), create_tenant("e2e-admin-b-" + tag())
        _, _, username, password = granted_user(tenant_a, ["system:post:query"])
        token = login_token(tenant_a, username, password)
        # 没有 system:dept:create：参数校验失败先返回 400，参数合法才轮到 403
        self.assertEqual(api("POST", "/system/dept/create", {"name": "d", "sort": 1, "status": 5}, token, tenant_a),
                         invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": "d", "sort": 1, "status": 0}, token, tenant_a),
                         FORBIDDEN)
        role = {"name": "e2e", "code": "e2e_" + tag(), "sort": 1, "status": 5}
        self.assertEqual(api("POST", "/system/role/create", role, token, tenant_a), invalid("状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/role/create", {**role, "status": 0}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/post/delete", token=token, tenant_id=tenant_a),
                         error(400, "请求参数缺失:id"))
        self.assertEqual(api("GET", "/system/dict-type/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10}), FORBIDDEN)
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10}), FORBIDDEN)
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 10})["code"], 0)
        # 只需登录的接口
        for path in ("/system/dept/simple-list", "/system/post/list-all-simple", "/system/dict-type/simple-list",
                     "/system/dict-data/list-all-simple", "/system/role/simple-list", "/system/menu/simple-list",
                     "/system/user/simple-list", "/system/user/profile/get", "/system/post/simple-list",
                     "/system/dict-data/simple-list"):
            with self.subTest(path=path):
                self.assertEqual(api("GET", path, token=token, tenant_id=tenant_a)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/system/dept/simple-list", headers=tenant_headers(tenant_a)),
                         UNAUTHORIZED)

        # 两个租户的数据互不可见：令牌所属租户之外的 tenant-id 直接拒绝
        user_b = create_user(tenant_b, "e2eb" + tag(), "pass1234")
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(api("GET", "/system/user/get", query={"id": user_b}, tenant_id=root_tenant), ok(None))
        page = api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 100}, tenant_id=root_tenant)
        self.assertNotIn(int(user_b), [item["id"] for item in page["data"]["list"]])
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_b,
                             query={"pageNo": 1, "pageSize": 10}), error(403, "您无权访问该租户的数据"))
        self.assertEqual(api("GET", "/system/user/page", token=token, tenant_id=tenant_b,
                             query={"pageNo": 1, "pageSize": 10}), error(403, "您无权访问该租户的数据"))
        self.assertEqual(api("POST", "/system/user/create", {"username": "ab_cd", "nickname": "n", "password": "pass1234"},
                             token, tenant_a), invalid("用户账号由 数字、字母 组成"))
        self.assertEqual(api("POST", "/system/user/create", {"username": "abcd" + tag(), "nickname": "n",
                                                             "password": "pass1234"}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("PUT", "/system/user/update-password", {"id": user_b, "password": "pass5678"},
                             tenant_id=root_tenant), error(1002003003, "用户不存在"))
        post = {"name": "e2e" + tag(), "code": "e2e_" + tag(), "sort": 1, "status": 5}
        # 没有 system:post:create：参数校验失败先返回 400，参数合法才轮到 403
        self.assertEqual(api("POST", "/system/post/create", post, token, tenant_a), invalid("必须在指定范围 [0, 1]"))
        self.assertEqual(api("POST", "/system/post/create", {**post, "status": 0}, token, tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/dept/list", token=token, tenant_id=tenant_a), FORBIDDEN)
        self.assertEqual(api("GET", "/system/dict-type/page", token=token, tenant_id=tenant_a), FORBIDDEN)
        self.assertEqual(request("GET", "/admin-api/system/post/simple-list", headers=tenant_headers(tenant_a)),
                         UNAUTHORIZED)
        # 两个租户的数据互不可见；令牌不能访问别的租户
        post_b = run_sql("INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES "
                         f"('b{tag()}', 'b{tag()}', 0, 0, {tenant_b}); SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(api("GET", "/system/post/page", token=token, tenant_id=tenant_a,
                             query={"pageNo": 1, "pageSize": 100})["data"]["list"], [])
        self.assertEqual(api("GET", "/system/post/get", query={"id": post_b}, tenant_id=root_admin()["tenant_id"]),
                         ok(None))

    def test_single_field_validation(self):
        root_tenant = root_admin()["tenant_id"]
        cases = (
            ("/system/dept/create", {"name": "x" * 31, "sort": 1, "status": 0}, "部门名称长度不能超过 30 个字符"),
            ("/system/dept/create", {"name": "x", "status": 0}, "显示顺序不能为空"),
            ("/system/dept/create", {"name": "x", "sort": 1, "status": 2}, "修改状态必须是 [0, 1]"),
            ("/system/post/create", {"name": "x", "code": "c" * 65, "sort": 1}, "岗位编码长度不能超过64个字符"),
            ("/system/dict-data/create", {"sort": 1, "label": "l", "value": " ", "dictType": "t", "status": 0},
             "字典键值不能为空"),
            ("/system/user/create", {"username": "abcd" + tag(), "nickname": "n", "password": "pass1234",
                                     "mobile": "12345"}, "手机号格式不正确"),
            ("/system/dept/create", {"name": " ", "sort": 1, "status": 0}, "部门名称不能为空"),
            ("/system/dept/create", {"name": "d", "sort": 1, "status": 0, "email": "x"}, "邮箱格式不正确"),
            ("/system/dept/create", {"name": "d", "sort": 1, "status": 0, "phone": "1" * 12},
             "联系电话长度不能超过11个字符"),
            ("/system/post/create", {"name": "p", "code": " ", "sort": 1}, "岗位编码不能为空"),
            ("/system/post/create", {"name": "p", "code": "c", "sort": 1, "status": 9}, "必须在指定范围 [0, 1]"),
            ("/system/dict-type/create", {"name": "n", "status": 0}, "字典类型不能为空"),
            ("/system/dict-type/create", {"name": "n", "type": "t" * 101, "status": 0},
             "字典类型类型长度不能超过 100 个字符"),
            ("/system/dict-data/create", {"sort": 1, "label": "l", "value": "v", "dictType": "t", "status": 3},
             "修改状态必须是 [0, 1]"),
            ("/system/user/create", {"username": "ab_cd", "nickname": "n", "password": "pass1234"},
             "用户账号由 数字、字母 组成"),
            ("/system/user/create", {"username": "abcd" + tag(), "nickname": "n"}, "密码不能为空"),
            ("/system/user/create", {"username": "abcd" + tag(), "nickname": "n", "password": "pass1234",
                                     "email": "x"}, "邮箱格式不正确"),
            ("/system/user/create", {"username": "abcd" + tag(), "nickname": "n", "password": "123"},
             "密码长度为 4-16 位"),
            ("/system/user/create", {"username": "abcd" + tag(), "nickname": "n", "password": "pass1234",
                                     "mobile": "12345678901"}, "手机号格式不正确"),
        )
        for path, body, msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(api("POST", path, body, tenant_id=root_tenant), invalid(msg))
        self.assertEqual(api("GET", "/system/post/page", query={"pageNo": 1, "pageSize": 0}, tenant_id=root_tenant),
                         invalid("每页条数最小值为 1"))
        self.assertEqual(api("GET", "/system/user/page", query={"pageNo": 1, "pageSize": 0}, tenant_id=root_tenant),
                         invalid("每页条数最小值为 1"))
        # @InDict(common_status) 在 Bean Validation 阶段查字典
        self.assertEqual(api("PUT", "/system/user/update-status", {"id": 1, "status": 2}, tenant_id=root_tenant),
                         invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(api("GET", "/system/dict-data/page", query={"label": "l" * 101}, tenant_id=root_tenant),
                         invalid("字典标签长度不能超过100个字符"))
        self.assertEqual(api("GET", "/system/dict-type/page", query={"type": "t" * 101}, tenant_id=root_tenant),
                         invalid("字典类型类型长度不能超过100个字符"))
        self.assertEqual(api("GET", "/system/dict-data/page", query={"status": 2}, tenant_id=root_tenant),
                         invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(api("GET", "/system/post/page", query={"pageSize": 201}, tenant_id=root_tenant),
                         invalid("每页条数最大值为 200"))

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

        # 仅本人：范围外的用户详情为 null，精简列表也按数据权限过滤
        self.assertEqual(api("GET", "/system/user/get", token=token, tenant_id=tenant_id, query={"id": peer}),
                         ok(None))
        simple = api("GET", "/system/user/simple-list", token=token, tenant_id=tenant_id)["data"]
        self.assertEqual([item["id"] for item in simple], [int(viewer)])

        # 批量删除部门先校验每个部门都在数据范围内，避免「部分成功」
        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_dept WHERE id = {dept_b};"), [["0"]])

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
        self.assertEqual(api("GET", "/system/user/get", token=token, tenant_id=tenant_id, query={"id": viewer})["code"],
                         FORBIDDEN["code"])
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_dept WHERE id = {dept_b};"), [["0"]])


class OperateLogTest(OperateLogCases, unittest.TestCase):
    maxDiff = None


class TenantAdminTest(TenantAdminCases, unittest.TestCase):
    maxDiff = None

    def test_tenant_fields_update_and_page(self):
        root_tenant, suffix = root_admin()["tenant_id"], tag()
        menu_1 = int(create_menu("e2e 字段 " + suffix, f"e2e:{suffix}:f", menu_type=3))
        package_id = new_package(root_tenant, "e2e 字段套餐 " + suffix, [menu_1])
        name, site = "e2e-fields-" + suffix, f"a{suffix}.e2e.test"
        base = {"name": name, "contactName": "联系人", "contactMobile": "15601691300", "status": 0,
                "websites": [site, f" b{suffix}.e2e.test "], "packageId": package_id,
                "expireTime": "2099-01-02 03:04:05", "accountCount": 9,
                "username": "e2ef" + suffix, "password": "pass1234"}
        created = api("POST", "/system/tenant/create", base, tenant_id=root_tenant)
        self.assertEqual(created["code"], 0, created)
        tenant_id = int(created["data"])
        # 写库：websites 逗号拼接（原样），过期时间按服务时区的本地时间
        self.assertEqual(run_sql(f"SELECT websites, expire_time, contact_mobile FROM system_tenant WHERE id = {tenant_id};"),
                         [[f"{site}, b{suffix}.e2e.test ", "2099-01-02 03:04:05", "15601691300"]])
        got = api("GET", "/system/tenant/get", query={"id": tenant_id}, tenant_id=root_tenant)["data"]
        self.assertCountEqual(list(got), ["id", "name", "contactName", "contactMobile", "status", "websites", "packageId",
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
        self.assertCountEqual(list(got), ["id", "name", "status", "remark", "menuIds", "createTime"])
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
        tenant = {"contactName": "c", "status": 0, "packageId": 1, "accountCount": 1,
                  "expireTime": 4070908800000, "username": "e2e" + tag(), "password": "pass1234"}
        self.assertEqual(api("POST", "/system/tenant/create", tenant, token=token, tenant_id=tenant_id),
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

    def test_wire_and_permissions(self):
        root_tenant = root_admin()["tenant_id"]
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
        if env("E2E_DB_KIND") in ("oceanbase", "sqlserver"):
            return bool(oceanbase_sessions(self.statement))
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
        if env("E2E_DB_KIND") in ("mariadb", "tidb", "oceanbase"):
            before = before.replace("FOR SHARE", "LOCK IN SHARE MODE")
        self.gate = RowLock(None, None, lock_sql="SELECT 1")
        self.statement = f"DO GET_LOCK('{self.gate.name}', 60)"
        # OceanBase 在客户端退出后异步回收会话。取得闸门后立即显式释放，避免留下命名锁。
        release = f"DO RELEASE_LOCK('{self.gate.name}'); " if env("E2E_DB_KIND") == "oceanbase" else ""
        self.sql = f"BEGIN; {before}; {self.statement}; {release}" + (f"{after}; " if after else "") + "COMMIT;"
        self.rows, self.error, self.connection = None, None, None
        self.thread = threading.Thread(target=self._run)
        self.thread.start()

    def waiters(self):
        """此刻在等闸门的会话的连接编号。"""
        if env("E2E_DB_KIND") in ("oceanbase", "sqlserver"):
            return oceanbase_sessions(self.statement)
        if is_postgres():
            probe = ("SELECT pid FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
                     f"AND {postgres_lock_wait(advisory=True)} "
                     f"AND query LIKE '%pg_advisory_xact_lock(0, {lock_key(self.gate.name)})%';")
        else:
            state = "" if env("E2E_DB_KIND") == "tidb" else "AND STATE = 'User lock' "
            probe = ("SELECT ID FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                     f"{state}AND INFO LIKE '%GET_LOCK(%{self.gate.name}%';")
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


class PackageLockMixin:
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


class PackageConsistencyTest(PackageLockMixin, unittest.TestCase):
    """套餐缩减与角色菜单分配并发（Go 增强：分配在事务里对租户行、套餐行加共享锁后过滤，套餐更新先锁套餐行、
    READ_COMMITTED）。另一个会话（MySQL / PostgreSQL）的事务持锁后停在闸门处，模拟正在进行的套餐改动或角色菜单分配；
    被测请求发出后，观察到它阻塞在套餐行的加锁查询上（GatedSession、wait_blocked_update）且尚未返回，才放行该事务
    提交。并发用例以这一观察为前提，没观察到等锁即失败，不会退化成先后到达；先后到达的结果另由
    test_serial_order_same_result 断言。"""
    maxDiff = None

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
        """另一个会话 NOWAIT 取这一行的写锁：取不到（MySQL 3572，MariaDB 与 OceanBase 1205，PostgreSQL 55P03，
        SQL Server 1222）为 True。"""
        try:
            run_sql(f"BEGIN; {self.lock} NOWAIT; COMMIT;")
        except RuntimeError as error:
            expected = {"mariadb": r"ERROR 1205 \(HY000\).*Lock wait timeout exceeded",
                        "oceanbase": r"ERROR 1205 \(HY000\).*Lock wait timeout exceeded",
                        "sqlserver": r"Msg 1222, [^\n]*\nLock request time out period exceeded",
                        }.get(env("E2E_DB_KIND"), "3572|could not obtain lock")
            self.assertRegex(str(error), expected)
            return True
        return False

    def assert_rollback_released(self):
        if env("E2E_DB_KIND") == "oceanbase":
            # obclient 因语句出错退出后，服务端异步回滚。用独立事务实际取得同一行锁后再核实 NOWAIT。
            self.assertEqual(run_sql(f"SET SESSION ob_trx_lock_timeout = 10000000; BEGIN; {self.lock}; COMMIT;"),
                             [[self.dept]])
        self.assertFalse(self.row_locked())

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
        # 先同步到事务结束，再开始观察。即使 SLEEP(0) 也可能被并行查询捕获。
        self.assertEqual(held.join(), [[self.dept]])
        self.assertFalse(held.wait_locked(), "观察开始前目标事务已正常提交")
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
        self.assert_rollback_released()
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
        if is_sqlserver():
            self.skipTest("SQL Server 的夹具会话未观察到竞争 UPDATE 的行锁等待，无法证明闸门提交顺序")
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
        self.assert_rollback_released()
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
        try:
            run_sql(f"KILL {gated.gate.connection};")
        except RuntimeError as error:
            # SQL Server 已自动结束的会话再次 KILL 会报 Process ID inactive，按幂等 close 处理。
            if not (is_sqlserver() and "not an active process ID" in str(error)):
                raise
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


class CrudTest(MenuCrudCases, unittest.TestCase):
    maxDiff = None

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


class TwoTenantTest(TwoTenantLogCases, unittest.TestCase):
    """部门、岗位、用户岗位、操作日志按租户隔离：另一个租户的数据在当前租户读不到、改不到，唯一性校验也只在租户内。"""
    maxDiff = None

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
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=foreign), ok(True))
        self.assertEqual(run_sql(f"SELECT deleted + 0 FROM system_post WHERE id = {foreign};"), [["0"]])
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

    def test_dict_is_shared(self):
        dict_type = "e2e_shared_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "共享" + self.suffix, "type": dict_type, "status": 0})["data"]
        other_admin = "e2eo" + self.suffix
        create_admin(self.other, other_admin, "pass1234")
        token = login_token(self.other, other_admin, "pass1234")
        got = api("GET", "/system/dict-type/get", token=token, tenant_id=self.other, query={"id": type_id})
        self.assertEqual(got["data"]["type"], dict_type)
        self.assertEqual(api("POST", "/system/dict-type/create", {"name": "x" + self.suffix, "type": dict_type,
                                                                   "status": 0}, token, self.other),
                         error(1002006004, "已经存在该类型的字典类型"))


class WireTest(CollectionWireCases, unittest.TestCase):
    """集合与查询参数的边界：null 成员按各接口的 Java 结果处理、
    @RequestParam 转换失败的文案（Spring 6.2.19 实测）、@URL 端口、不校验的角色分页、纯空白模糊查询。"""
    maxDiff = None

    def test_request_param_mismatch_messages(self):
        prefix = "请求参数类型错误:Method parameter "
        for path in ("/system/user/get", "/system/dept/get", "/system/post/get"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path, id="abc"), error(400, prefix + (
                    "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
                    'For input string: "abc"')))
                self.assertEqual(self.call("GET", path, id="0x1g"), error(400, prefix + (
                    "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
                    'For input string: "1g" under radix 16')))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids="1, x ,2"), error(400, prefix + (
            "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; "
            "For input string: \"1,x,2\"")))
        self.assertEqual(self.call("GET", "/system/dept/list", status="x"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' "
            "for property 'status'; For input string: \"x\""))
        self.assertEqual(self.call("GET", "/system/post/page", status="x"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' "
            "for property 'status'; For input string: \"x\""))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo="y"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' "
            "for property 'pageNo'; For input string: \"y\""))

    def test_avatar_url_port(self):
        # 登录契约会校验共享管理员的初始头像，修改个人资料用独立账号。
        _, _, username, password = granted_user(self.tenant_id, [], data_scope=5)
        token = login_token(self.tenant_id, username, password)
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8x/a.png"}, token=token),
                         invalid("头像地址格式不正确"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:-2/a.png"}, token=token),
                         invalid("头像地址格式不正确"))
        self.assertEqual(self.call("PUT", "/system/user/profile/update", {"avatar": "http://a.com:8080/a.png"},
                                   token=token), ok(True))

    def test_request_param_positions(self):
        # 查询串、表单体与 `ids[]` 回退都能取到 @RequestParam；JSON 体不算参数。方括号要编码，Tomcat 10.1 对未编码的返回 HTTP 400
        post_id = self.call("POST", "/system/post/create", {"name": "位置 " + self.suffix, "code": "pos" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        self.assertEqual(self.call("GET", "/system/post/get", **{"id": post_id})["data"]["id"], post_id)
        headers = {**bearer(root_token(), self.tenant_id), "Content-Type": "application/x-www-form-urlencoded"}
        form = request("POST", "/admin-api/system/post/delete-list", headers=headers, data=f"ids={post_id}".encode())
        self.assertEqual(form["code"], 405, form)
        self.assertEqual(request("DELETE", f"/admin-api/system/post/delete-list?ids%5B%5D={post_id}",
                                 headers=bearer(root_token(), self.tenant_id)), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 0)
        self.assertEqual(self.call("DELETE", "/system/post/delete", {"id": post_id}), error(400, "请求参数缺失:id"))

    def test_post_page_without_text(self):
        # 纯空白的模糊条件不加筛选（StringUtils.hasText）
        total = count(f"SELECT COUNT(*) FROM system_post WHERE tenant_id = {self.tenant_id} AND deleted = b'0';")
        self.assertEqual(self.call("GET", "/system/post/page", name=" \t", pageSize="100")["data"]["total"], total)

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

    def test_blank_like_and_time_range(self):
        posts = count(f"SELECT COUNT(*) FROM system_post WHERE tenant_id = {self.tenant_id} AND deleted = b'0';")
        # 纯空白的模糊条件不加筛选（StringUtils.hasText）
        self.assertEqual(self.call("GET", "/system/post/page", name=" \t", pageSize="100")["data"]["total"], posts)
        dict_type = "e2e_tr_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "时间" + self.suffix, "type": dict_type, "status": 0})["data"]
        page = self.call("GET", "/system/dict-type/page", type=dict_type,
                         **{"createTime[0]": "2000-01-01 00:00:00", "createTime[1]": "2999-01-01 00:00:00"})
        self.assertEqual([item["id"] for item in page["data"]["list"]], [type_id])
        page = self.call("GET", "/system/dict-type/page", type=dict_type, createTime="2000-01-01 00:00:00,2000-01-02 00:00:00")
        self.assertEqual(page["data"], {"list": [], "total": 0})
        # 文案取自 Spring 6.2.19 ServletRequestDataBinder 实测（python/tests/framework/fixtures/time_range_spring_probe.tsv、
        # query_object_bind_probe.tsv）：下标形式的目标类型按源码顺序列出字段注解，DictTypePageReqVO 为
        # @DateTimeFormat、@Schema
        self.assertEqual(self.call("GET", "/system/dict-type/page", **{"createTime[0]": "bad"}), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' "
            "for property 'createTime[0]'; Failed to convert from type [java.lang.String] to type "
            "[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema "
            "java.time.LocalDateTime] for value [bad]"))

    def test_time_range_converts_every_element(self):
        # 独立验收发现：Spring 转换整个 LocalDateTime[]，第三项非法同样 400；第三项合法时只用前两项过滤
        dict_type = "e2e_tr3_" + self.suffix
        type_id = self.call("POST", "/system/dict-type/create",
                            {"name": "三项" + self.suffix, "type": dict_type, "status": 0})["data"]
        first, second = "2000-01-01 00:00:00", "2999-01-01 00:00:00"
        # 下标形式的目标类型按源码顺序列出字段注解：DictTypePageReqVO 为 @DateTimeFormat、@Schema，ConfigPageReqVO 相反
        dtf, schema = "@org.springframework.format.annotation.DateTimeFormat", "@io.swagger.v3.oas.annotations.media.Schema"
        for path, annotations in (("/system/dict-type/page", f"{dtf} {schema}"), ("/infra/config/page", f"{schema} {dtf}")):
            with self.subTest(path=path, form="comma"):
                self.assertEqual(self.call("GET", path, createTime=f"{first},{second},bad"), invalid(
                    "Failed to convert property value of type 'java.lang.String' to required type "
                    "'java.time.LocalDateTime[]' for property 'createTime'; Failed to convert from type "
                    f"[java.lang.String] to type [java.time.LocalDateTime] for value [{first},{second},bad]"))
            with self.subTest(path=path, form="index"):
                self.assertEqual(self.call("GET", path, **{"createTime[0]": first, "createTime[1]": second,
                                                           "createTime[2]": "bad"}), invalid(
                    "Failed to convert property value of type 'java.lang.String' to required type "
                    "'java.time.LocalDateTime' for property 'createTime[2]'; Failed to convert from type "
                    f"[java.lang.String] to type [{annotations} java.time.LocalDateTime] for value [bad]"))
            with self.subTest(path=path, form="repeated"):
                self.assertEqual(self.call("GET", path, createTime=[first, second, "bad"]), invalid(
                    "Failed to convert property value of type 'java.lang.String[]' to required type "
                    "'java.time.LocalDateTime[]' for property 'createTime'; Failed to convert from type "
                    f"[java.lang.String] to type [java.time.LocalDateTime] for value [{first}]"))
        page = self.call("GET", "/system/dict-type/page", type=dict_type,
                         createTime=f"{first},{second},2000-01-02 00:00:00")["data"]
        self.assertEqual([item["id"] for item in page["list"]], [type_id])
        page = self.call("GET", "/system/dict-type/page", type=dict_type,
                         **{"createTime[0]": first, "createTime[1]": second, "createTime[2]": first})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [type_id])
        # 下标超出 autoGrowCollectionLimit 或不是整数：Java 抛 InvalidPropertyException / NumberFormatException
        self.assertEqual(self.call("GET", "/system/dict-type/page", **{"createTime[256]": first}), SYSTEM_ERROR)
        self.assertEqual(self.call("GET", "/system/dict-type/page", **{"createTime[x]": first}), SYSTEM_ERROR)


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
        self.assertCountEqual(list(body["data"]["list"][0]), ["id", "logType", "userId", "userType", "traceId", "username",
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
        # 保留 Java 默认的成本 4 和已采用的成本 10，同时验证初始密码可用。
        row, = run_sql(f"SELECT email, mobile, avatar, LEFT(password, 7) FROM system_users WHERE id = {user_id};")
        self.assertEqual(row[:3], ["", "", ""])
        self.assertIn(row[3], ("$2a$04$", "$2a$10$"))
        initial_token = login_token(self.tenant_id, username, "pass1234")
        self.assertEqual(self.info(initial_token)["code"], 0)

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

    def test_update_without_id(self):
        # AdminUserServiceImpl#updateUser 不带编号：updateById 匹配不到行；updateUserPost 按 user_id 为 null 查不到已有的
        # 岗位，每次都插入，省略的 user_id 落到列默认值 0；昵称、头像不为 null 时取修改前的用户为空指针，岗位一起回滚
        taken, free = "e2enoid" + self.suffix, "e2efree" + self.suffix
        create_user(self.tenant_id, taken, "pass1234")
        posts = sorted(self.call("POST", "/system/post/create", {"name": f"无编号{index}{self.suffix}", "sort": 0, "status": 0,
                                                                 "code": f"ni{index}{self.suffix}"})["data"] for index in (1, 2))
        in_posts = f"post_id IN ({posts[0]}, {posts[1]})"
        self.addCleanup(run_sql, f"DELETE FROM system_user_post WHERE {in_posts};")

        def update(**values):
            return self.call("PUT", "/system/user/update", {"username": free, "password": "pass1234", **values})

        def user_posts():
            return run_sql(f"SELECT user_id, post_id, tenant_id FROM system_user_post WHERE {in_posts} AND deleted = b'0' "
                           "ORDER BY post_id, id;")

        self.assertEqual(update(username=taken, postIds=posts), error(1002003000, "用户账号已经存在"))
        for values in ({"nickname": "n"}, {"avatar": "http://a.com/a.png"}):
            with self.subTest(values):
                self.assertEqual(update(**values, postIds=posts), SYSTEM_ERROR)
        self.assertEqual(update(), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_user_post WHERE {in_posts};"), 0)
        for times in (1, 2):
            with self.subTest(times=times):
                self.assertEqual(update(postIds=posts), ok(True))
                self.assertEqual(user_posts(), [["0", str(post), str(self.tenant_id)] for post in posts for _ in range(times)])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(free)};"), 0)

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
        self.assertEqual(run_sql(f"SELECT nickname, avatar, updater FROM system_users WHERE id = {user_id};"),
                         [["改" + suffix, "http://a.com:8080/a.png", str(user_id)]])
        # 匿名登录更新最后登录时间，此时没有已登录的操作人。
        login_token(tenant_id, username, "pass5678")
        self.assertEqual(run_sql(f"SELECT updater FROM system_users WHERE id = {user_id};"), [["NULL"]])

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


class TwoTenantOperateLogTest(unittest.TestCase):
    def test_operate_log(self):
        tenant_id, other = root_admin()["tenant_id"], create_tenant("e2e-two-log-" + tag())

        def insert_log(owner, biz_id):
            return run_sql("INSERT INTO system_operate_log (user_id, type, sub_type, biz_id, action, tenant_id) VALUES "
                           f"(1, 'e2e 跨租户', '查询', {biz_id}, 'e2e', {owner}); SELECT LAST_INSERT_ID();")[-1][0]

        foreign_biz, own_biz = 9_000_000_000 + secrets.randbelow(10 ** 9), 8_000_000_000 + secrets.randbelow(10 ** 9)
        foreign = insert_log(other, foreign_biz)
        own = insert_log(tenant_id, own_biz)

        def call(path, **query):
            return api("GET", path, tenant_id=tenant_id, query=query)

        self.assertEqual(call("/system/operate-log/get", id=foreign), ok(None))
        self.assertEqual(call("/system/operate-log/get", id=own)["data"]["bizId"], own_biz)
        self.assertEqual(call("/system/operate-log/page", pageNo=1, pageSize=10, bizId=foreign_biz),
                         ok({"list": [], "total": 0}))
        page = call("/system/operate-log/page", pageNo=1, pageSize=10, bizId=own_biz)["data"]
        self.assertEqual(([item["id"] for item in page["list"]], page["total"]), ([int(own)], 1))


if __name__ == "__main__":
    unittest.main()
