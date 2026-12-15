"""PHP System / Infra 第一组的补充 HTTP E2E：e2e/go 用例之外的边界（部门数据范围、请求参数绑定、角色与授权的集合、
用户、租户与套餐），以及 PHP 照 Java、与 Go 不同的分支（run_tests.py 排除的 e2e/go 用例），断言与 e2e/go 同源。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- DeptDataPermissionRule（部门表按 id，仅本人时 null = null）、PermissionServiceImpl#getDeptDataPermission、
  DeptServiceImpl#validateDeptListDataScope / deleteDeptList
- Spring 6.2 @RequestParam List<Long> / Long 的转换与文案（Go 已实跑 Spring 6.2.19 核对）、PageParam 的 @Valid 文案、
  数据绑定的类型错误文案（BindException）
- DictTypeDO、DictDataDO、ConfigDO 是 @TenantIgnore：各租户看到同一份
- DictTypeServiceImpl#deleteDictTypeList 先 selectByIds（空集合报系统异常）
"""

import unittest

from e2e_support import create_menu, create_role, create_tenant, create_user, is_postgres, root_admin, run_sql, sql_string
from test_system_admin import (FORBIDDEN, SYSTEM_ERROR, api, count, create_dept, error, granted_user, invalid,
                               login_token, ok, role_menus, tag)

MISMATCH = "请求参数类型错误:Method parameter "


class DeptDataScopeTest(unittest.TestCase):
    """五种数据范围下 /system/dept/list 的可见部门（e2e/go DataScopeTest 的部门一半）。"""
    maxDiff = None

    def test_five_data_scopes_on_dept(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-php-scope-" + suffix)
        dept_a = create_dept(tenant_id, "A" + suffix)
        dept_a1 = create_dept(tenant_id, "A1" + suffix, parent_id=dept_a)
        dept_b = create_dept(tenant_id, "B" + suffix)
        viewer, role_id, username, password = granted_user(tenant_id, ["system:dept:query", "system:dept:delete"])
        run_sql(f"UPDATE system_users SET dept_id = {dept_a} WHERE id = {viewer};")
        token = login_token(tenant_id, username, password)

        def visible():
            depts = api("GET", "/system/dept/list", token=token, tenant_id=tenant_id)
            self.assertEqual(depts["code"], 0, depts)
            return sorted(item["id"] for item in depts["data"])

        ids = lambda *values: sorted(int(value) for value in values)  # noqa: E731
        cases = (
            (1, "", ids(dept_a, dept_a1, dept_b)),
            (2, f"[{dept_b}]", ids(dept_a, dept_b)),
            (3, "", ids(dept_a)),
            (4, "", ids(dept_a, dept_a1)),
            (5, "", []),
        )
        for scope, dept_ids, depts in cases:
            with self.subTest(scope=scope):
                run_sql(f"UPDATE system_role SET data_scope = {scope}, data_scope_dept_ids = {sql_string(dept_ids)} "
                        f"WHERE id = {role_id};")
                self.assertEqual(visible(), depts)

        # 范围外的部门：读不到、改不到；批量删除先校验范围，不部分成功
        run_sql(f"UPDATE system_role SET data_scope = 3, data_scope_dept_ids = '' WHERE id = {role_id};")
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id,
                             query={"ids": f"{dept_a},{dept_b}"}),
                         error(1002004008, f"部门({dept_b})不在数据权限范围内，禁止操作"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_dept WHERE id IN ({dept_a}, {dept_b}) AND deleted = b'0';"), 2)
        # null 成员只在全部数据权限时放过；空集合不校验范围
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id, query={"ids": ","}),
                         error(1002004008, "部门(null)不在数据权限范围内，禁止操作"))
        self.assertEqual(api("DELETE", "/system/dept/delete-list", token=token, tenant_id=tenant_id, query={"ids": ""}),
                         ok(True))


class RequestParamWireTest(unittest.TestCase):
    """@RequestParam 列表与数值的边界（e2e/go WireTest 中部门、岗位、字典的部分）。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, **query):
        return api(method, path, body, token=token, tenant_id=self.tenant_id, query=query or None)

    def test_null_and_empty_members(self):
        dept_1 = create_dept(self.tenant_id, "空 1 " + self.suffix)
        dept_2 = create_dept(self.tenant_id, "空 2 " + self.suffix)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", ids=f"{dept_1},,{dept_2}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_dept WHERE id IN ({dept_1}, {dept_2}) AND deleted = b'0';"), 0)

        post_id = self.call("POST", "/system/post/create", {"name": "空岗 " + self.suffix, "code": "nd" + self.suffix,
                                                            "sort": 0, "status": 0})["data"]
        for path in ("/system/post/delete-list", "/system/dept/delete-list", "/system/dict-data/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(self.call("DELETE", path, ids=""), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete-list", ids=""), SYSTEM_ERROR)
        self.assertEqual(self.call("DELETE", "/infra/config/delete-list", ids=""), SYSTEM_ERROR)
        # 只有 null 成员：selectByIds 生成 IN (null, null) 匹配不到行，成功
        self.assertEqual(self.call("DELETE", "/system/dict-type/delete-list", ids=","), ok(True))
        self.assertEqual(self.call("DELETE", "/infra/config/delete-list", ids=","), ok(True))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids=f",{post_id}"), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_post WHERE id = {post_id} AND deleted = b'0';"), 0)
        self.assertEqual(self.call("DELETE", "/system/post/delete-list"), error(400, "请求参数缺失:ids"))
        # ids[] 写法（name 完全不存在时回退读取 name[]）
        dept_3 = create_dept(self.tenant_id, "空 3 " + self.suffix)
        self.assertEqual(self.call("DELETE", "/system/dept/delete-list", **{"ids[]": [dept_3]}), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_dept WHERE id = {dept_3} AND deleted = b'0';"), 0)

    def test_mismatch_messages(self):
        self.assertEqual(self.call("GET", "/system/dept/get", id="abc"), error(400, MISMATCH + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"abc\"")))
        self.assertEqual(self.call("GET", "/system/post/get", id="0x1g"), error(400, MISMATCH + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"1g\" under radix 16")))
        self.assertEqual(self.call("DELETE", "/system/post/delete-list", ids="1, x ,2"), error(400, MISMATCH + (
            "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; "
            "For input string: \"1,x,2\"")))
        # 十六进制：0x 前缀按 16 进制解析（Spring NumberUtils.decode）
        dept_id = int(create_dept(self.tenant_id, "十六进制 " + self.suffix))
        self.assertEqual(self.call("GET", "/system/dept/get", id=hex(dept_id))["data"]["id"], dept_id)

    def test_page_binding(self):
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=1, pageSize=0), invalid("每页条数最小值为 1"))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=1, pageSize=201), invalid("每页条数最大值为 200"))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=0), invalid("页码最小值为 1"))
        self.assertEqual(self.call("GET", "/system/post/page", pageNo=""), invalid("页码不能为空"))
        # 类型错误先于 @Valid 校验，多个时取参数名最小的一个
        self.assertEqual(self.call("GET", "/system/post/page", pageSize=0, status="x"), invalid(
            "Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' for "
            "property 'status'; For input string: \"x\""))
        self.assertEqual(self.call("GET", "/system/dict-data/page", status=5), invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(self.call("GET", "/system/dict-type/page", type="t" * 101), invalid("字典类型类型长度不能超过100个字符"))
        self.assertEqual(self.call("GET", "/infra/config/page", **{"createTime[0]": "2026-13-01 00:00:00"}), invalid(
            "Failed to convert property value of type 'java.lang.String[]' to required type 'java.time.LocalDateTime[]' "
            "for property 'createTime'; Failed to convert from type [java.lang.String] to type "
            "[@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] for value [2026-13-01 00:00:00]"))
        # 创建时间区间：Vue3 qs 的 createTime[0]、createTime[1]
        key = "e2e.range." + self.suffix
        self.call("POST", "/infra/config/create", {"category": "e2e", "name": "区间", "key": key, "value": "v",
                                                   "visible": True})
        page = self.call("GET", "/infra/config/page", key=key, **{"createTime[0]": "2000-01-01 00:00:00",
                                                                  "createTime[1]": "2999-01-01 00:00:00"})["data"]
        self.assertEqual(page["total"], 1)
        page = self.call("GET", "/infra/config/page", key=key, createTime="2999-01-01 00:00:00,2999-12-31 00:00:00")["data"]
        self.assertEqual(page, {"list": [], "total": 0})


class RoleMenuWireTest(unittest.TestCase):
    """菜单、角色与授权的集合边界（e2e/go WireTest 中不依赖用户、租户、套餐接口的部分）与两租户隔离。"""
    maxDiff = None

    def setUp(self):
        self.tenant_id = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, path, body, token=token, tenant_id=tenant_id or self.tenant_id, query=query or None)

    def role(self, code):
        body = self.call("POST", "/system/role/create", {"name": "角色" + code, "code": code, "sort": 1, "status": 0})
        self.assertEqual(body["code"], 0, body)
        return body["data"]

    def test_null_members(self):
        role_id = self.role("e2e_nr_" + self.suffix)
        user_id = int(create_user(self.tenant_id, "e2enr" + self.suffix, "pass1234"))
        assign = "/system/permission/assign-user-role"
        self.assertEqual(self.call("POST", assign, {"userId": user_id, "roleIds": [role_id]}), ok(True))
        # 用户角色含 null：Java 插入 role_id 为 NULL 失败，整体回滚
        self.assertEqual(self.call("POST", assign, {"userId": user_id, "roleIds": [None, ""]}), SYSTEM_ERROR)
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id), ok([role_id]))
        # 显式 null 按空集合（CollUtil.emptyIfNull）：收回全部角色
        self.assertEqual(self.call("POST", assign, {"userId": user_id, "roleIds": None}), ok(True))
        self.assertEqual(self.call("GET", "/system/permission/list-user-roles", userId=user_id), ok([]))

        # 角色菜单含 null：按租户菜单 removeIf 时去掉；不存在的菜单也去掉；显式 null 是 NPE
        menu_id = int(create_menu("e2e null " + self.suffix, f"e2e:{self.suffix}:null", menu_type=3))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu",
                                   {"roleId": role_id, "menuIds": [None, menu_id, 999999999]}), ok(True))
        self.assertEqual(role_menus(role_id), [menu_id])
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu", {"roleId": role_id, "menuIds": None}),
                         SYSTEM_ERROR)
        self.assertEqual(self.call("POST", "/system/permission/assign-role-menu", {"roleId": role_id}), ok(True))
        self.assertEqual(role_menus(role_id), [])
        # 数据权限部门含 null：Java 把 null 存进 JSON 列，PHP 不保存 null 成员，按系统异常拒绝（同 Go）
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [None]}), SYSTEM_ERROR)
        # 内置角色：Java 先 validateRoleForUpdate 报不能操作内置角色，走不到 null 成员（Go 在绑定阶段就按系统异常拒绝，
        # 所以 e2e/go 的 WireTest.test_null_members_in_json_sets 在 run_tests.py 排除）
        system_role = int(create_role(self.tenant_id, "e2e_ns_" + self.suffix))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": system_role, "dataScope": 2, "dataScopeDeptIds": [None]}),
                         error(1002002003, "不能操作类型为系统内置的角色"))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 6}), invalid("数据范围必须是 [1, 2, 3, 4, 5]"))
        self.assertEqual(self.call("POST", "/system/permission/assign-role-data-scope",
                                   {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [3, 1, 17]}), ok(True))
        # Set<Long> 按 Java HashSet 顺序写入 JSON 列（1、17 同桶按插入顺序）
        self.assertEqual(run_sql(f"SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = {role_id};"),
                         [["2", "[1,17,3]"]])

        # 批量删除：角色按顺序校验到 null 报不存在；菜单 null 键整体回滚；空集合成功
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=f"{role_id},,"),
                         error(1002002000, "角色不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE id = {role_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/menu/delete-list", ids=f"{menu_id},"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_menu WHERE id = {menu_id} AND deleted = b'0';"), 1)
        for path in ("/system/role/delete-list", "/system/menu/delete-list"):
            with self.subTest(path=path):
                self.assertEqual(self.call("DELETE", path, ids=""), ok(True))
        self.assertEqual(self.call("DELETE", "/system/role/delete-list", ids=str(role_id)), ok(True))
        self.assertEqual(self.call("DELETE", "/system/menu/delete-list", ids=str(menu_id)), ok(True))
        # deleteByIds 按 updateFill 写 updater
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED), updater FROM system_role WHERE id = {role_id};"),
                         [["1", str(root_admin()["user_id"])]])

    def test_role_page_and_system_role(self):
        roles = count(f"SELECT COUNT(*) FROM system_role WHERE tenant_id = {self.tenant_id} AND deleted = b'0';")
        # RolePageReqVO 没有 @Valid：负的 pageSize 不统计、不加 LIMIT；显式空值拆箱 NPE
        page = self.call("GET", "/system/role/page", pageSize="-5")["data"]
        self.assertEqual((page["total"], len(page["list"])), (0, roles))
        self.assertEqual(self.call("GET", "/system/role/page", pageNo=""), SYSTEM_ERROR)
        self.assertEqual(self.call("GET", "/system/role/page", name=" \t", pageSize="100")["data"]["total"], roles)
        # 系统内置角色不能改、删；super_admin 标识不能用
        builtin = run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, "
                          f"tenant_id) VALUES ('内置{self.suffix}', 'b_{self.suffix}', 0, 1, '', 0, 1, {self.tenant_id}); "
                          "SELECT LAST_INSERT_ID();")[-1][0]
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=builtin), error(1002002003, "不能操作类型为系统内置的角色"))
        self.assertEqual(self.call("POST", "/system/role/create", {"name": "超" + self.suffix, "code": "super_admin",
                                                                   "sort": 1, "status": 0}),
                         error(1002002005, "标识【super_admin】不能使用"))
        got = self.call("GET", "/system/role/get", id=builtin)["data"]
        self.assertEqual((got["type"], got["dataScope"], got["dataScopeDeptIds"]), (1, 1, None))

    def test_two_tenants_and_permissions(self):
        other = create_tenant("e2e-php-role-" + self.suffix)
        foreign = create_role(other, "e2e_fr_" + self.suffix)
        self.assertEqual(self.call("GET", "/system/role/get", id=foreign), ok(None))
        self.assertEqual(self.call("DELETE", "/system/role/delete", id=foreign), error(1002002000, "角色不存在"))
        self.assertNotIn(int(foreign), [item["id"] for item in self.call("GET", "/system/role/simple-list")["data"]])
        # 同名角色只在本租户内判重
        own = self.role("e2e_fr_" + self.suffix)
        self.assertNotEqual(own, int(foreign))
        # 别的租户的用户：没有角色权限码时参数校验先于 403
        _, _, username, password = granted_user(other, ["system:menu:query"])
        token = login_token(other, username, password)
        self.assertEqual(self.call("POST", "/system/role/create", {"name": "n", "code": "c", "sort": 1, "status": 5},
                                   token=token, tenant_id=other), invalid("状态必须是 [0, 1]"))
        self.assertEqual(self.call("POST", "/system/role/create", {"name": "n", "code": "c", "sort": 1, "status": 0},
                                   token=token, tenant_id=other), FORBIDDEN)
        self.assertEqual(self.call("POST", "/system/menu/create", {"name": " ", "type": 1, "sort": 1, "parentId": 0,
                                                                   "status": 0}, token=token, tenant_id=other),
                         invalid("菜单名称不能为空"))
        # 系统租户（套餐 0）的普通用户：菜单列表是全部菜单
        menus = self.call("GET", "/system/menu/list", token=token, tenant_id=other)["data"]
        self.assertEqual(len(menus), count("SELECT COUNT(*) FROM system_menu WHERE deleted = b'0';"))
        # 操作日志按租户隔离、只读
        self.assertEqual(self.call("GET", "/system/operate-log/page", token=token, tenant_id=other,
                                   pageNo=1, pageSize=10), FORBIDDEN)


class UserWireTest(unittest.TestCase):
    """用户管理的集合边界、字段差异日志、数据范围下的写操作、账号额度与个人中心（e2e/go WireTest 中依赖租户、套餐接口的
    用例仍整条排除，这里取用户部分）。断言来源：AdminUserServiceImpl、UserController、UserProfileController、
    UserSaveReqVO（@DiffLogField）、UserProfileUpdateReqVO。"""
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant_id = self.root["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, path, body, token=token, tenant_id=tenant_id or self.tenant_id, query=query or None)

    def test_sets_and_request_params(self):
        username = "e2epu" + self.suffix
        user = {"username": username, "nickname": "集合" + self.suffix, "password": "pass1234", "postIds": [None]}
        # 岗位含 null：validatePostList 先遍历到 null，报岗位不存在，不写库
        self.assertEqual(self.call("POST", "/system/user/create", user), error(1002005000, "当前岗位不存在"))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
        posts = [self.call("POST", "/system/post/create", {"name": f"岗{i}{self.suffix}", "code": f"p{i}{self.suffix}",
                                                            "sort": i, "status": 0})["data"] for i in range(2)]
        user_id = self.call("POST", "/system/user/create", {**user, "postIds": posts})["data"]
        # post_ids 列按 Java HashSet 的顺序写 JSON
        stored = run_sql(f"SELECT post_ids FROM system_users WHERE id = {user_id};")[-1][0]
        self.assertEqual(sorted(int(item) for item in stored.strip("[]").split(",")), sorted(posts))
        # 批量删除含 null 成员：清理缓存时键为 null，整体回滚；空集合成功；列表的 null 成员匹配不到行
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=f"{user_id},,"), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE id = {user_id} AND deleted = b'0';"), 1)
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=""), ok(True))
        self.assertEqual(self.call("GET", "/system/user/list", ids=""), ok([]))
        self.assertEqual([item["id"] for item in self.call("GET", "/system/user/list", ids=f"{user_id},,")["data"]],
                         [user_id])
        self.assertEqual(self.call("GET", "/system/user/get", id="abc"), error(400, MISMATCH + (
            "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; "
            "For input string: \"abc\"")))
        # 昵称为空白时返回空列表；否则去掉首尾空白后模糊匹配
        self.assertEqual(self.call("GET", "/system/user/list-by-nickname", nickname=" \t"), ok([]))
        self.assertEqual(self.call("GET", "/system/user/list-by-nickname"), error(400, "请求参数缺失:nickname"))
        found = self.call("GET", "/system/user/list-by-nickname", nickname=f" 集合{self.suffix} ")["data"]
        self.assertEqual([item["id"] for item in found], [user_id])
        # 删除按 deleteById 补 updater，并删除用户岗位
        self.assertEqual(self.call("DELETE", "/system/user/delete-list", ids=str(user_id)), ok(True))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED), updater FROM system_users WHERE id = {user_id};"),
                         [["1", str(self.root["user_id"])]])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_user_post WHERE user_id = {user_id} AND deleted = b'0';"), 0)

    def test_diff_log_with_post_and_sex_labels(self):
        nickname = "差异" + self.suffix
        user_id = self.call("POST", "/system/user/create", {"username": "e2edf" + self.suffix, "nickname": nickname,
                                                            "password": "pass1234", "sex": 1, "postIds": []})["data"]
        post_name = "日志岗" + self.suffix
        post_id = self.call("POST", "/system/post/create", {"name": post_name, "code": "lg" + self.suffix, "sort": 0,
                                                            "status": 0})["data"]
        detail = self.call("GET", "/system/user/get", id=user_id)["data"]
        self.assertEqual((detail["email"], detail["mobile"], detail["sex"], detail["postIds"], detail["status"]),
                         ("", "", 1, [], 0))
        update = {key: detail[key] for key in ("id", "username", "nickname", "remark", "deptId", "postIds", "email",
                                               "mobile", "sex", "avatar")}
        update.update(sex=2, postIds=[post_id], remark="备注")
        self.assertEqual(self.call("PUT", "/system/user/update", update), ok(True))
        self.assertEqual(run_sql("SELECT post_id FROM system_user_post "
                                 f"WHERE user_id = {user_id} AND deleted = b'0';"), [[str(post_id)]])
        logs = run_sql("SELECT sub_type, action FROM system_operate_log WHERE type = 'SYSTEM 用户' "
                       f"AND biz_id = {user_id} ORDER BY id;")
        self.assertEqual(logs, [
            ["创建用户", f"创建了用户【{nickname}】"],
            ["更新用户", f"更新了用户【{nickname}】: 【岗位】添加了【{post_name}】；【备注】从【空】修改为【备注】；"
                     "【用户性别】从【男】修改为【女】"],
        ])

    def test_data_scope_writes_and_account_count(self):
        other = create_tenant("e2e-php-user-" + self.suffix)
        dept_a, dept_b = create_dept(other, "A" + self.suffix), create_dept(other, "B" + self.suffix)
        viewer, _, username, password = granted_user(
            other, ["system:user:query", "system:user:create", "system:user:update", "system:user:delete"], data_scope=3)
        run_sql(f"UPDATE system_users SET dept_id = {dept_a} WHERE id = {viewer};")
        target = create_user(other, "e2eout" + self.suffix, "pass1234")
        run_sql(f"UPDATE system_users SET dept_id = {dept_b} WHERE id = {target};")
        token = login_token(other, username, password)

        def call(method, path, body=None, **query):
            return self.call(method, path, body, token=token, tenant_id=other, **query)

        # 范围外的用户：查不到；修改照常成功但不改行；删除报不存在
        self.assertEqual(call("GET", "/system/user/get", id=target), ok(None))
        self.assertEqual(call("PUT", "/system/user/update", {"id": int(target), "username": "e2eout" + self.suffix,
                                                             "nickname": "改"}), ok(True))
        self.assertEqual(run_sql(f"SELECT nickname FROM system_users WHERE id = {target};"), [["e2eout" + self.suffix]])
        self.assertEqual(call("DELETE", "/system/user/delete", id=target), error(1002003003, "用户不存在"))
        self.assertEqual(call("PUT", "/system/user/update-status", {"id": int(target), "status": 1}),
                         error(1002003003, "用户不存在"))
        # 唯一性校验忽略数据权限
        self.assertEqual(call("POST", "/system/user/create", {"username": "e2eout" + self.suffix, "nickname": "n",
                                                              "password": "pass1234"}),
                         error(1002003000, "用户账号已经存在"))
        # 账号额度按数据权限内的用户数计（只看得到自己）
        run_sql(f"UPDATE system_tenant SET account_count = 1 WHERE id = {other};")
        body = {"username": "e2enew" + self.suffix, "nickname": "新", "password": "pass1234", "deptId": int(dept_a)}
        self.assertEqual(call("POST", "/system/user/create", body), error(1002003008, "创建用户失败，原因：超过租户最大租户配额(1)！"))
        run_sql(f"UPDATE system_tenant SET account_count = 2 WHERE id = {other};")
        created = call("POST", "/system/user/create", body)
        self.assertEqual(created["code"], 0, created)
        page = call("GET", "/system/user/page", pageNo=1, pageSize=10)["data"]
        self.assertEqual(sorted(item["id"] for item in page["list"]), sorted([int(viewer), created["data"]]))
        self.assertEqual({item["deptName"] for item in page["list"]}, {"A" + self.suffix})
        # 按部门筛选：子部门查询与用户查询都受数据权限约束
        self.assertEqual(call("GET", "/system/user/page", pageNo=1, pageSize=10, deptId=dept_b)["data"],
                         {"list": [], "total": 0})
        # 别的租户看不到
        self.assertEqual(self.call("GET", "/system/user/get", id=target), ok(None))

    def test_status_validation_and_profile(self):
        other = create_tenant("e2e-php-prof-" + self.suffix)
        dept = create_dept(other, "资料" + self.suffix)
        viewer, role_id, username, password = granted_user(other, ["system:user:query"])
        run_sql(f"UPDATE system_users SET dept_id = {dept} WHERE id = {viewer};")
        token = login_token(other, username, password)

        def call(method, path, body=None, **query):
            return self.call(method, path, body, token=token, tenant_id=other, **query)

        # @InEnum 与 @InDict 先于权限码；合法后才 403
        self.assertEqual(call("PUT", "/system/user/update-status", {"id": int(viewer), "status": 2}),
                         invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(call("PUT", "/system/user/update-status", {"status": 1}), invalid("角色编号不能为空"))
        self.assertEqual(call("PUT", "/system/user/update-status", {"id": int(viewer), "status": 1}), FORBIDDEN)
        self.assertEqual(call("PUT", "/system/user/update-password", {"id": int(viewer), "password": "123"}),
                         invalid("密码长度为 4-16 位"))

        profile = call("GET", "/system/user/profile/get")["data"]
        self.assertEqual((profile["id"], profile["username"], profile["roles"], profile["dept"], profile["posts"]),
                         (int(viewer), username, [{"id": int(role_id), "name": "e2e 角色"}],
                          {"id": int(dept), "name": "资料" + self.suffix, "parentId": 0}, None))
        self.assertEqual(call("PUT", "/system/user/profile/update", {"mobile": "123"}), invalid("手机号长度必须 11 位"))
        self.assertEqual(call("PUT", "/system/user/profile/update", {"avatar": "ftp://a.com:2x"}),
                         invalid("头像地址格式不正确"))
        self.assertEqual(call("PUT", "/system/user/profile/update", {"nickname": "资料改", "sex": 2}), ok(True))
        self.assertEqual(run_sql(f"SELECT nickname, sex, updater FROM system_users WHERE id = {viewer};"),
                         [["资料改", "2", str(viewer)]])
        self.assertEqual(call("PUT", "/system/user/profile/update-password", {"oldPassword": "wrong1", "newPassword": "pass5678"}),
                         error(1002003005, "用户密码校验失败"))
        self.assertEqual(call("PUT", "/system/user/profile/update-password", {"oldPassword": password, "newPassword": "pass5678"}),
                         ok(True))
        login_token(other, username, "pass5678")


class TenantIgnoreAndPermissionTest(unittest.TestCase):
    """字典两张表忽略租户；只需登录的精简列表；参数校验先于权限码。"""
    maxDiff = None

    def test_dict_shared_and_permissions(self):
        suffix = tag()
        root_tenant = root_admin()["tenant_id"]
        dict_type = "e2e_php_" + suffix
        type_id = api("POST", "/system/dict-type/create", {"name": "共享" + suffix, "type": dict_type, "status": 0},
                      tenant_id=root_tenant)["data"]
        api("POST", "/system/dict-data/create", {"sort": 1, "label": "甲", "value": "a", "dictType": dict_type,
                                                 "status": 0, "colorType": "primary"}, tenant_id=root_tenant)
        other = create_tenant("e2e-php-dict-" + suffix)
        _, _, username, password = granted_user(other, ["system:dict:query"])
        token = login_token(other, username, password)
        self.assertEqual(api("GET", "/system/dict-type/get", token=token, tenant_id=other, query={"id": type_id})
                         ["data"]["type"], dict_type)
        simple = api("GET", "/system/dict-data/simple-list", token=token, tenant_id=other)["data"]
        self.assertIn({"dictType": dict_type, "value": "a", "label": "甲", "colorType": "primary", "cssClass": ""}, simple)
        # 部门、岗位的精简列表只要求登录，按租户隔离
        own = create_dept(other, "本租户" + suffix)
        simple_depts = api("GET", "/system/dept/simple-list", token=token, tenant_id=other)["data"]
        self.assertEqual([item["id"] for item in simple_depts], [int(own)])
        self.assertEqual(api("GET", "/system/post/list-all-simple", token=token, tenant_id=other), ok([]))
        # 没有 create 权限：参数校验失败先返回 400，参数合法才 403
        self.assertEqual(api("POST", "/system/dict-type/create", {"name": " ", "type": "x", "status": 0}, token, other),
                         invalid("字典名称不能为空"))
        self.assertEqual(api("POST", "/system/dict-type/create", {"name": "n", "type": "x" + suffix, "status": 0},
                             token, other), FORBIDDEN)
        self.assertEqual(api("POST", "/system/dept/create", {"name": "n", "sort": 1, "status": 3}, token, other),
                         invalid("修改状态必须是 [0, 1]"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": "n", "sort": 1, "status": 0, "email": "x"},
                             token, other), invalid("邮箱格式不正确"))
        self.assertEqual(api("POST", "/system/dept/create", {"name": "n", "sort": 1, "status": 0}, token, other),
                         FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/post/delete", token=token, tenant_id=other), error(400, "请求参数缺失:id"))
        # 审计字段：creator 是登录用户
        self.assertEqual(run_sql(f"SELECT creator FROM system_dict_type WHERE id = {type_id};")[-1][0],
                         str(root_admin()["user_id"]))


class TenantWireTest(unittest.TestCase):
    """租户与套餐管理的边界（e2e/go TenantAdminTest、PackageConsistencyTest 之外）：套餐菜单的 HashSet 顺序与 null 成员、
    停用与重名、域名重复、过期时间按 JDBC 舍入到秒、两张表忽略租户（其它租户有权限即可见）、参数校验先于权限码。"""
    maxDiff = None

    def setUp(self):
        self.root_tenant = root_admin()["tenant_id"]
        self.suffix = tag()

    def call(self, method, path, body=None, token=None, tenant_id=None, **query):
        return api(method, path, body, token=token, tenant_id=tenant_id or self.root_tenant, query=query or None)

    def tenant_body(self, package_id, **overrides):
        return {"name": "e2e-php-tenant-" + self.suffix, "contactName": "联系人" + self.suffix, "status": 0,
                "websites": [], "packageId": package_id, "expireTime": 4070908800000, "accountCount": 5,
                "username": "e2epta" + self.suffix, "password": "pass1234", **overrides}

    def test_package(self):
        name, root_user = "e2e php 套餐 " + self.suffix, str(root_admin()["user_id"])
        create = "/system/tenant-package/create"
        self.assertEqual(self.call("POST", create, {"name": "", "status": 0, "menuIds": []}), invalid("套餐名不能为空"))
        # @NotEmpty 放行空白名；名字唯一校验对空白名（StrUtil.isBlank）跳过，可以重复创建
        blanks = [self.call("POST", create, {"name": " ", "status": 1, "menuIds": []})["data"] for _ in range(2)]
        self.assertEqual(self.call("DELETE", "/system/tenant-package/delete-list", ids=",".join(map(str, blanks))), ok(True))
        self.assertEqual(self.call("POST", create, {"name": name, "status": 0}), invalid("关联的菜单编号不能为空"))
        # 菜单含 null：Java 把 null 存进 JSON 列，PHP 不保存 null 成员，按系统异常拒绝（同 Go）
        self.assertEqual(self.call("POST", create, {"name": name, "status": 0, "menuIds": [None]}), SYSTEM_ERROR)
        package_id = self.call("POST", create, {"name": name, "status": 0, "menuIds": [3, 1, 17, 3], "remark": "r"})["data"]
        self.assertEqual(run_sql(f"SELECT menu_ids, creator FROM system_tenant_package WHERE id = {package_id};"),
                         [["[1,17,3]", root_user]])
        got = self.call("GET", "/system/tenant-package/get", id=package_id)["data"]
        self.assertEqual({k: got[k] for k in ("id", "name", "status", "remark", "menuIds")},
                         {"id": package_id, "name": name, "status": 0, "remark": "r", "menuIds": [1, 17, 3]})
        self.assertIsInstance(got["createTime"], int)
        self.assertEqual(self.call("POST", create, {"name": name, "status": 0, "menuIds": []}),
                         error(1002016003, "已经存在该名字的租户套餐"))
        page = self.call("GET", "/system/tenant-package/page", pageNo=1, pageSize=10, name=name)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [package_id]))
        self.assertIn({"id": package_id, "name": name}, self.call("GET", "/system/tenant-package/get-simple-list")["data"])

        # 停用：remark 为 null 不改；不在精简列表；创建租户报已禁用
        self.assertEqual(self.call("PUT", "/system/tenant-package/update",
                                   {"id": package_id, "name": name, "status": 1, "menuIds": [1, 17, 3]}), ok(True))
        self.assertEqual(run_sql(f"SELECT status, remark, updater FROM system_tenant_package WHERE id = {package_id};"),
                         [["1", "r", root_user]])
        self.assertNotIn(package_id, [item["id"] for item in self.call("GET", "/system/tenant-package/simple-list")["data"]])
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(package_id)),
                         error(1002016002, f"名字为【{name}】的租户套餐已被禁用"))
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(999_999_999)),
                         error(1002016000, "租户套餐不存在"))
        self.assertEqual(self.call("PUT", "/system/tenant-package/update",
                                   {"id": 999_999_999, "name": "x" + self.suffix, "status": 0, "menuIds": []}),
                         error(1002016000, "租户套餐不存在"))

        # 删除：单个先校验存在；批量不校验存在
        self.assertEqual(self.call("DELETE", "/system/tenant-package/delete", id=999_999_999),
                         error(1002016000, "租户套餐不存在"))
        self.assertEqual(self.call("DELETE", "/system/tenant-package/delete-list", ids=f"{package_id},999999999"), ok(True))
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED), updater FROM system_tenant_package WHERE id = {package_id};"),
                         [["1", root_user]])
        self.assertEqual(self.call("GET", "/system/tenant-package/get", id=package_id), ok(None))

    def test_tenant(self):
        package_id = self.call("POST", "/system/tenant-package/create",
                               {"name": "e2e php 租户套餐 " + self.suffix, "status": 0, "menuIds": []})["data"]
        site_1, site_2 = f"a-{self.suffix}.example", f"b-{self.suffix}.example:8080"
        self.assertEqual(self.call("POST", "/system/tenant/create", self.tenant_body(package_id, username=None)),
                         invalid("用户账号、密码不能为空"))
        # 带毫秒的过期时间：JDBC 写 datetime 列时由 MySQL 舍入到秒
        body = self.tenant_body(package_id, websites=[site_1, site_2], expireTime=4070908800600, contactMobile="13800000000")
        tenant_id = self.call("POST", "/system/tenant/create", body)["data"]
        self.assertEqual(run_sql(f"SELECT websites, package_id, account_count, contact_user_id IS NOT NULL, creator "
                                 f"FROM system_tenant WHERE id = {tenant_id};"),
                         [[f"{site_1},{site_2}", str(package_id), "5", "1", str(root_admin()["user_id"])]])
        got = self.call("GET", "/system/tenant/get", id=tenant_id)["data"]
        self.assertEqual({k: got[k] for k in ("id", "name", "contactName", "contactMobile", "status", "websites",
                                              "packageId", "expireTime", "accountCount")},
                         {"id": tenant_id, "name": body["name"], "contactName": body["contactName"],
                          "contactMobile": "13800000000", "status": 0, "websites": [site_1, site_2],
                          # MySQL datetime 把 .600 舍入到下一秒；PostgreSQL timestamp 原样存毫秒，读出同 Java
                          "packageId": package_id, "expireTime": 4070908800600 if is_postgres() else 4070908801000,
                          "accountCount": 5})
        self.assertEqual(self.call("POST", "/system/tenant/create",
                                   self.tenant_body(package_id, name="e2e-php-other-" + self.suffix, websites=[site_2])),
                         error(1002015005, f"域名为【{site_2}】的租户已存在"))

        # 修改：websites 缺省不改，日期字符串按系统时区；保留自己的域名不算重复
        update = {k: v for k, v in body.items() if k not in ("username", "password", "websites", "contactMobile")}
        self.assertEqual(self.call("PUT", "/system/tenant/update",
                                   {**update, "id": tenant_id, "expireTime": "2099-02-01 00:00:00", "accountCount": 9}),
                         ok(True))
        self.assertEqual(run_sql(f"SELECT websites, expire_time, account_count, contact_mobile FROM system_tenant "
                                 f"WHERE id = {tenant_id};"),
                         [[f"{site_1},{site_2}", "2099-02-01 00:00:00", "9", "13800000000"]])
        self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": tenant_id, "websites": [site_1]}),
                         ok(True))
        self.assertEqual(run_sql(f"SELECT websites FROM system_tenant WHERE id = {tenant_id};"), [[site_1]])
        # 系统租户（套餐 0）不能修改、删除；不存在报不存在
        self.assertEqual(self.call("PUT", "/system/tenant/update", {**update, "id": int(self.root_tenant)}),
                         error(1002015003, "系统租户不能进行修改、删除等操作！"))
        self.assertEqual(self.call("DELETE", "/system/tenant/delete", id=999_999_999), error(1002015000, "租户不存在"))
        page = self.call("GET", "/system/tenant/page", pageNo=1, pageSize=10, name=body["name"], contactName="联系人")["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [tenant_id]))

        # 两张表忽略租户：其它租户里有查询权限的用户也能看到；没有创建权限时参数校验先于权限码
        other = create_tenant("e2e-php-tv-" + self.suffix)
        _, _, username, password = granted_user(other, ["system:tenant:query", "system:tenant-package:query"])
        token = login_token(other, username, password)
        self.assertEqual(api("GET", "/system/tenant/get", token=token, tenant_id=other, query={"id": tenant_id})
                         ["data"]["name"], body["name"])
        self.assertEqual(api("GET", "/system/tenant-package/get", token=token, tenant_id=other, query={"id": package_id})
                         ["data"]["id"], package_id)
        self.assertEqual(api("POST", "/system/tenant/create", {**body, "name": None}, token, other), invalid("租户名不能为空"))
        self.assertEqual(api("POST", "/system/tenant/create", body, token, other), FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/tenant-package/delete", token=token, tenant_id=other,
                             query={"id": package_id}), FORBIDDEN)

        # 套餐正在使用时不能删除；删除租户后可以
        self.assertEqual(self.call("DELETE", "/system/tenant-package/delete", id=package_id),
                         error(1002016001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"))
        self.assertEqual(self.call("DELETE", "/system/tenant/delete-list", ids=str(tenant_id)), ok(True))
        self.assertEqual(self.call("GET", "/system/tenant/get", id=tenant_id), ok(None))
        self.assertEqual(self.call("DELETE", "/system/tenant-package/delete", id=package_id), ok(True))


if __name__ == "__main__":
    unittest.main()
