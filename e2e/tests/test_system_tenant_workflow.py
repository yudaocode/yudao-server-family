"""系统管理与基础设施的 HTTP E2E：只经 HTTP 驱动真实服务，SQL 仅用于查菜单编号与断言。

链路：租户套餐 → 创建租户（含管理员）→ 新租户管理员建部门、用户、角色并分配菜单与数据权限 →
数据权限过滤 → 跨租户隔离 → 操作日志 → 禁用后令牌失效；文件配置 → 上传 → 下载 → 删除；API 访问日志。

断言来源（Java 基线 9be291b8）：TenantServiceImpl、AdminUserServiceImpl、PermissionServiceImpl、
DeptDataPermissionRule、FileServiceImpl、FileConfigServiceImpl、ApiAccessLogFilter。
"""

import secrets
import time
import unittest
import uuid

from e2e_support import create_admin, create_tenant, env, request, root_admin, run_sql
from support.workflow_fixtures import PNG, as_id, ok, upload
from test_auth_login import bearer, login, tenant_headers
from tests import test_tenant as tenants

PACKAGE_PERMISSIONS = (
    "system:user:query", "system:user:create", "system:user:update", "system:dept:query", "system:dept:create",
    "system:role:query", "system:role:create", "system:permission:assign-role-menu",
    "system:permission:assign-role-data-scope", "system:permission:assign-user-role", "system:operate-log:query",
)


def headers_of(tenant_id, token):
    return {"tenant-id": str(tenant_id), "Authorization": "Bearer " + token}


def tenant_login(tenant_id, username, password):
    return ok(login(username, password, headers={"tenant-id": str(tenant_id)}))["accessToken"]


def usernames(headers, prefix):
    page = ok(request("GET", "/admin-api/system/user/page?pageNo=1&pageSize=100", headers=headers))
    return sorted(user["username"] for user in page["list"] if user["username"].startswith(prefix))


def menu_ids(permissions):
    quoted = ",".join("'" + permission + "'" for permission in permissions)
    rows = run_sql(f"SELECT MIN(id) FROM system_menu WHERE deleted = 0 AND status = 0 AND permission IN ({quoted}) GROUP BY permission;")
    return [int(row[0]) for row in rows]


class SystemAdminTest(unittest.TestCase):
    maxDiff = None

    def test_visit_tenant(self):
        suffix = secrets.token_hex(3)
        target = create_tenant("e2e-visit-" + suffix)
        create_admin(target, "e2evisit" + suffix, "pass1234")
        disabled = create_tenant("e2e-visit-off-" + suffix, status=1)
        token = login()["data"]["accessToken"]
        page = "/admin-api/system/user/page?pageNo=1&pageSize=10&username=e2evisit" + suffix
        body = request("GET", page, headers={**bearer(token), "visit-tenant-id": target})
        self.assertEqual(body["code"], 0, body)
        self.assertEqual([user["username"] for user in body["data"]["list"]], ["e2evisit" + suffix])
        body = request("GET", page, headers={**bearer(token), "visit-tenant-id": disabled})
        # TenantSecurityWebFilter 校验原租户，TenantVisitContextInterceptor 切换后不再校验目标状态。
        self.assertEqual(body, {"code": 0, "msg": "", "data": {"total": 0, "list": []}})
        # 没有 system:tenant:visit 的用户
        run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
                f"('e2eplain{suffix}', (SELECT password FROM (SELECT password FROM system_users WHERE username = "
                f"'e2evisit{suffix}') t), 'plain', 0, {target});")
        plain = login("e2eplain" + suffix, "pass1234", headers=tenant_headers(target))["data"]["accessToken"]
        body = request("GET", page, headers={**bearer(plain, target), "visit-tenant-id": root_admin()["tenant_id"]})
        self.assertEqual(body, {"code": 403, "msg": "您无权切换租户", "data": None})

    def test_pre_login_tenant_endpoints(self):
        tenants.assert_simple_list_and_website(self, multiple_sites=False)

    def test_tenant_data_scope_isolation_logs_and_revocation(self):
        suffix = uuid.uuid4().hex[:6]
        root = bearer(ok(login())["accessToken"])

        # 套餐只含本用例需要的菜单；租户管理员拿到套餐内的全部菜单
        package_menus = menu_ids(PACKAGE_PERMISSIONS)
        self.assertEqual(len(package_menus), len(PACKAGE_PERMISSIONS))
        package = as_id(ok(request("POST", "/admin-api/system/tenant-package/create", headers=root, body={
            "name": "e2e-pkg-" + suffix, "status": 0, "menuIds": package_menus, "remark": "e2e"})))
        tenant = as_id(ok(request("POST", "/admin-api/system/tenant/create", headers=root, body={
            "name": "e2e-tenant-" + suffix, "contactName": "e2e", "status": 0, "websites": [],
            "packageId": package, "expireTime": 4102416000000, "accountCount": 10,
            "username": "e2eadm" + suffix, "password": "pass1234"})))
        admin = headers_of(tenant, tenant_login(tenant, "e2eadm" + suffix, "pass1234"))

        # 部门 d1 ⊃ d2，用户 u1∈d1、u2∈d2
        d1 = as_id(ok(request("POST", "/admin-api/system/dept/create", headers=admin, body={
            "name": "总部", "parentId": 0, "sort": 1, "status": 0})))
        d2 = as_id(ok(request("POST", "/admin-api/system/dept/create", headers=admin, body={
            "name": "分部", "parentId": d1, "sort": 1, "status": 0})))
        prefix = "e2eu" + suffix
        u1 = as_id(ok(request("POST", "/admin-api/system/user/create", headers=admin, body={
            "username": prefix + "a", "nickname": "甲" + suffix, "password": "pass1234", "deptId": d1})))
        as_id(ok(request("POST", "/admin-api/system/user/create", headers=admin, body={
            "username": prefix + "b", "nickname": "乙" + suffix, "password": "pass1234", "deptId": d2})))

        # 角色：只给用户查询菜单，数据权限「本部门」，再分给 u1
        role = as_id(ok(request("POST", "/admin-api/system/role/create", headers=admin, body={
            "name": "查看员", "code": "e2e_viewer", "sort": 1, "status": 0})))
        ok(request("POST", "/admin-api/system/permission/assign-role-menu", headers=admin, body={
            "roleId": role, "menuIds": menu_ids(["system:user:query"])}))
        ok(request("POST", "/admin-api/system/permission/assign-role-data-scope", headers=admin, body={
            "roleId": role, "dataScope": 3, "dataScopeDeptIds": []}))
        ok(request("POST", "/admin-api/system/permission/assign-user-role", headers=admin, body={
            "userId": u1, "roleIds": [role]}))
        viewer = headers_of(tenant, tenant_login(tenant, prefix + "a", "pass1234"))
        self.assertEqual(usernames(viewer, prefix), [prefix + "a"])
        ok(request("POST", "/admin-api/system/permission/assign-role-data-scope", headers=admin, body={
            "roleId": role, "dataScope": 4, "dataScopeDeptIds": []}))
        self.assertEqual(usernames(viewer, prefix), [prefix + "a", prefix + "b"])
        # 没分配的权限：403
        denied = request("POST", "/admin-api/system/dept/create", headers=viewer, body={
            "name": "x", "parentId": 0, "sort": 1, "status": 0})
        self.assertEqual(denied["code"], 403, denied)

        # 跨租户：平台租户看不到、取不到新租户的用户
        self.assertEqual(usernames(root, prefix), [])
        self.assertIsNone(ok(request("GET", f"/admin-api/system/user/get?id={u1}", headers=root)))

        # 操作日志落在新租户：建租户时的管理员（昵称取联系人）+ 两个用户
        logs = ok(request("GET", "/admin-api/system/operate-log/page?pageNo=1&pageSize=50", headers=admin))["list"]
        actions = {log["action"] for log in logs if log["subType"] == "创建用户"}
        self.assertEqual(actions, {"创建了用户【e2e】", f"创建了用户【甲{suffix}】", f"创建了用户【乙{suffix}】"})

        # 禁用 u1：其令牌立即失效
        ok(request("PUT", "/admin-api/system/user/update-status", headers=admin, body={"id": u1, "status": 1}))
        revoked = request("GET", "/admin-api/system/auth/get-permission-info", headers=viewer)
        self.assertEqual(revoked["code"], 401, revoked)

    def test_file_config_upload_download_and_api_log(self):
        root = bearer(ok(login())["accessToken"])
        masters = run_sql("SELECT id FROM infra_file_config WHERE master = TRUE AND deleted = 0;")
        config = as_id(ok(request("POST", "/admin-api/infra/file-config/create", headers=root, body={
            "name": "e2e-db", "storage": 1, "config": {"domain": env("E2E_BASE_URL")}})))
        ok(request("PUT", f"/admin-api/infra/file-config/update-master?id={config}", headers=root, body={}))
        try:
            url = ok(upload(root, "e2e.png", PNG, directory="e2e"))
            self.assertTrue(url.startswith(env("E2E_BASE_URL") + f"/admin-api/infra/file/{config}/get/e2e/"), url)
            status, headers, payload = request("GET", url[len(env("E2E_BASE_URL")):], raw=True)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/png;charset=UTF-8")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(payload, PNG)
            rejected = upload(root, "e2e.jpg", PNG)
            self.assertEqual(rejected["code"], 1001003004, rejected)
            page = ok(request("GET", "/admin-api/infra/file/page?pageNo=1&pageSize=10&path=e2e/", headers=root))
            self.assertEqual(page["list"][0]["url"], url)
            ok(request("DELETE", f"/admin-api/infra/file/delete?id={page['list'][0]['id']}", headers=root))
            status, _, payload = request("GET", url[len(env("E2E_BASE_URL")):], raw=True)
            self.assertEqual((status, payload), (404, b""))
        finally:
            if masters:
                ok(request("PUT", f"/admin-api/infra/file-config/update-master?id={masters[0][0]}", headers=root, body={}))
        ok(request("DELETE", f"/admin-api/infra/file-config/delete?id={config}", headers=root))

        # API 访问日志异步写入
        for _ in range(30):
            page = ok(request("GET", "/admin-api/infra/api-access-log/page?pageNo=1&pageSize=50"
                              "&requestUrl=/admin-api/infra/file-config/update-master", headers=root))
            if page["list"]:
                break
            time.sleep(0.2)
        self.assertTrue(page["list"], "没有 API 访问日志")
        self.assertEqual(page["list"][0]["resultCode"], 0)
        self.assertEqual(page["list"][0]["userId"], root_admin()["user_id"])


if __name__ == "__main__":
    unittest.main()
