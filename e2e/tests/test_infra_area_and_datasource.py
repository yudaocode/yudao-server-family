"""地区（IP 归属地）与数据源配置的 HTTP E2E：只经 HTTP 驱动真实服务。

链路：地区树 → IP 查地区；数据源配置主库 → 错误连接被拒 → 用本轮库（MySQL 或 PostgreSQL）的真实账号创建 →
密码 AES 密文落库 → 更新 → 删除 / 批量删除。

断言来源（Java 基线 9be291b8）：AreaController、AreaUtils、IPUtils、DataSourceConfigController、
DataSourceConfigServiceImpl。
"""

import os
import unittest
import urllib.parse

from e2e_support import aes_encrypt, env, is_postgres, is_sqlserver, request, root_admin, run_sql
from support.workflow_fixtures import as_id, ok
from test_auth_login import login


class AreaAndDataSourceTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        token = ok(login())["accessToken"]
        cls.headers = {"tenant-id": root_admin()["tenant_id"], "Authorization": "Bearer " + token}

    def get(self, path):
        return request("GET", path, headers=self.headers)

    def send(self, method, path, body=None):
        return request(method, path, headers=self.headers, body=body)

    def test_area_tree_and_ip(self):
        provinces = ok(self.get("/admin-api/system/area/tree"))
        self.assertEqual(len(provinces), 34)
        shanghai = next(p for p in provinces if p["id"] == 310000)
        self.assertEqual(shanghai["name"], "上海市")
        self.assertIn("浦东新区", [d["name"] for d in shanghai["children"][0]["children"]])
        for ip, expected in [
            ("114.114.114.114", "江苏省 南京市"),
            ("202.96.209.5", "上海市 上海市"),
            ("8.8.8.8", "美国"),
            # Java Integer.parseInt 接受 BMP 十进制数字（阿拉伯、全角），String.trim 去掉 ≤ U+0020 的字符
            ("١.٢.٣.٤", "美国"),
            ("１.２.３.４", "美国"),
            ("\t1.2.3.4 ", "美国"),
        ]:
            path = "/admin-api/system/area/get-by-ip?ip=" + urllib.parse.quote(ip)
            self.assertEqual(ok(self.get(path)), expected, repr(ip))
        # String.trim 不去 U+00A0、U+2003，ip2region 拒绝后落入系统异常
        for ip in ["bad", "\u00a0127.0.0.1\u00a0", "\u2003127.0.0.1\u2003"]:
            path = "/admin-api/system/area/get-by-ip?ip=" + urllib.parse.quote(ip)
            self.assertEqual(self.get(path)["code"], 500, repr(ip))
        self.assertEqual(request("GET", "/admin-api/system/area/tree", headers={"tenant-id": root_admin()["tenant_id"]})["code"], 401)

    def test_data_source_config_crud(self):
        run_sql("DELETE FROM infra_data_source_config WHERE name LIKE 'e2e-ds%'")
        master = ok(self.get("/admin-api/infra/data-source-config/get?id=0"))
        self.assertEqual((as_id(master["id"]), master["name"]), (0, "master"))
        self.assertEqual(master["username"], env("E2E_DB_USER"))
        scheme = "postgresql" if is_postgres() else ("sqlserver" if is_sqlserver() else "mysql")
        host = os.environ.get("E2E_DB_SERVER_HOST", "127.0.0.1")
        self.assertTrue(master["url"].startswith(f"jdbc:{scheme}://{host}:"), master)
        self.assertNotIn("password", master)
        if is_sqlserver():
            # SQL Server JDBC 属性使用分号分隔，主库地址已包含 encrypt=disable，不能再追加 URL 查询串。
            jdbc = master["url"]
        elif is_postgres():
            jdbc = master["url"] + "?sslmode=disable&currentSchema=public"
        else:
            jdbc = master["url"] + "?useSSL=false&serverTimezone=Asia/Shanghai"
        password = env("E2E_DB_PASSWORD")
        base = {"url": jdbc, "username": master["username"], "password": password}

        # 连接校验真实失败：密码错误、没有编入驱动的数据库、不可达
        for override in ({"password": "wrong"}, {"url": "jdbc:oracle:thin:@127.0.0.1:1521/x"},
                         {"url": f"jdbc:{scheme}://127.0.0.1:1/x"}):
            body = self.send("POST", "/admin-api/infra/data-source-config/create",
                             {**base, "name": "e2e-ds-bad", **override})
            self.assertEqual((body["code"], body["msg"]), (1001007001, "数据源配置不正确，无法进行连接"))
        body = self.send("POST", "/admin-api/infra/data-source-config/create", {**base, "name": None})
        self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:数据源名称不能为空"))

        ds_id = as_id(ok(self.send("POST", "/admin-api/infra/data-source-config/create", {**base, "name": "e2e-ds"})))
        # Java EncryptTypeHandler：AES/ECB，默认密钥 XDV71a+xqStEA3WH
        stored = run_sql(f"SELECT password FROM infra_data_source_config WHERE id = {ds_id}")[0][0]
        self.assertEqual(stored, aes_encrypt(password, "XDV71a+xqStEA3WH"))
        config = ok(self.get(f"/admin-api/infra/data-source-config/get?id={ds_id}"))
        self.assertEqual((config["name"], config["url"]), ("e2e-ds", jdbc))
        self.assertNotIn("password", config)
        names = [c["name"] for c in ok(self.get("/admin-api/infra/data-source-config/list"))]
        self.assertEqual(names[0], "master")
        self.assertIn("e2e-ds", names)

        body = self.send("PUT", "/admin-api/infra/data-source-config/update", {**base, "name": "e2e-ds2"})
        self.assertEqual(body["code"], 1001007000)
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/data-source-config/update",
                                     {**base, "id": ds_id, "name": "e2e-ds2"})))
        self.assertEqual(ok(self.get(f"/admin-api/infra/data-source-config/get?id={ds_id}"))["name"], "e2e-ds2")

        other = as_id(ok(self.send("POST", "/admin-api/infra/data-source-config/create", {**base, "name": "e2e-ds3"})))
        self.assertTrue(ok(self.send("DELETE", f"/admin-api/infra/data-source-config/delete?id={ds_id}")))
        self.assertEqual(self.send("DELETE", f"/admin-api/infra/data-source-config/delete?id={ds_id}")["code"], 1001007000)
        ids = urllib.parse.quote(f"{other}")
        self.assertTrue(ok(self.send("DELETE", f"/admin-api/infra/data-source-config/delete-list?ids={ids}")))
        names = [c["name"] for c in ok(self.get("/admin-api/infra/data-source-config/list"))]
        self.assertEqual([n for n in names if n.startswith("e2e-ds")], [])


if __name__ == "__main__":
    unittest.main()
