"""创建接口的显式编号，经真实 HTTP。

断言来源（Java 基线 9be291b8）：DeptServiceImpl/PostServiceImpl/DictTypeServiceImpl/DictDataServiceImpl 的 create
（BeanUtils.toBean 复制请求 id 后 insert）与 MyBatis-Plus 3.5.18.1 的主键策略：MySQL（IdType.AUTO）照写非空 id、
主键冲突为系统异常；PostgreSQL（IdType.INPUT + @KeySequence）由 SelectKeyGenerator 在插入前用 nextval 覆盖。
"""

import secrets
import unittest

from e2e_support import create_admin, create_tenant, is_postgres, is_sqlserver, request, run_sql, sql_string
from test_auth_login import bearer, login, tenant_headers
from support.workflow_fixtures import ok


class ExplicitIdTest(unittest.TestCase):
    """创建请求带 id：MySQL 照写、冲突为系统异常；PostgreSQL 取序列值。"""

    def test_create_with_explicit_id(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        suffix = secrets.token_hex(3)
        tenant = create_tenant("e2e-eid-" + suffix)
        password = "Pw-" + secrets.token_hex(6)
        username = "e2eeid" + suffix
        create_admin(tenant, username, password)
        headers = bearer(ok(login(username, password, headers=tenant_headers(tenant)))["accessToken"], tenant)
        base = 870_000_000 + int(suffix, 16) % 1_000_000 * 10
        dict_type = "e2e_eid_" + suffix
        name = "e2e-eid-" + suffix
        cases = [
            ("dept", "system_dept", {"name": name, "parentId": 0, "sort": 1, "status": 0},
             {"name": name + "-2"}),
            ("post", "system_post", {"name": name, "code": name, "sort": 1, "status": 0},
             {"name": name + "-2", "code": name + "-2"}),
            ("dict-type", "system_dict_type", {"name": name, "type": dict_type, "status": 0},
             {"name": name + "-2", "type": dict_type + "_2"}),
            ("dict-data", "system_dict_data", {"label": name, "value": "1", "dictType": dict_type, "sort": 1,
                                               "status": 0},
             {"label": name + "-2", "value": "2"}),
        ]
        for offset, (path, table, body, other) in enumerate(cases):
            explicit = base + offset
            # 先确认请求的编号没有行（含逻辑删除）
            self.assertEqual(run_sql(f"SELECT COUNT(*) FROM {table} WHERE id = {explicit};"), [["0"]], path)
            created = int(ok(request("POST", f"/admin-api/system/{path}/create", headers=headers,
                                     body=dict(body, id=explicit))))
            if is_postgres():
                self.assertNotEqual(created, explicit, path)
                self.assertEqual(run_sql(f"SELECT COUNT(*) FROM {table} WHERE id = {explicit};"), [["0"]], path)
                if table in ("system_dept", "system_post"):
                    # 实际落盘的行在请求租户下
                    self.assertEqual(run_sql(f"SELECT tenant_id FROM {table} WHERE id = {created};"),
                                     [[str(tenant)]], path)
            else:
                self.assertEqual(created, explicit, path)
                result = request("POST", f"/admin-api/system/{path}/create", headers=headers,
                                 body=dict(body, **other, id=explicit))
                self.assertEqual((result["code"], result["msg"]), (500, "系统异常"), path)
            self.assertEqual(run_sql(f"SELECT COUNT(*) FROM {table} WHERE id = {created} AND deleted = 0;"), [["1"]])
            third = {key: value.replace("-2", "-3").replace("_2", "_3") if key != "value" else "3"
                     for key, value in other.items()}
            omitted = int(ok(request("POST", f"/admin-api/system/{path}/create", headers=headers,
                                     body=dict(body, **third))))
            self.assertNotIn(omitted, (explicit, created), path)
        # 本轮写入的字典类型只有两种（带编号的一次与省略编号的 _3）；按精确 type 清理
        types = ", ".join(sql_string(value) for value in (dict_type, dict_type + "_3"))
        run_sql(f"DELETE FROM system_dict_data WHERE dict_type = {sql_string(dict_type)};"
                f"DELETE FROM system_dict_type WHERE type IN ({types});")
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_dict_type WHERE type IN ({types});"), [["0"]])


if __name__ == "__main__":
    unittest.main()
