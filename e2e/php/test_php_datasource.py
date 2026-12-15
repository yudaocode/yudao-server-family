"""数据源配置的 HTTP E2E（PHP 测试环境适配）：e2e/go/test_infra_datasource.py 按服务跑在宿主机写库地址
127.0.0.1:映射端口，PHP 的 FPM 在容器里，从服务看到的本轮库是网络里的容器名:3306（PostgreSQL 为 5432，
E2E_DB_SERVER_HOST），主库展示的也是这个地址。

这里继承共用用例类，把共用模块的 jdbc_url 换成服务能连上的地址后原样执行 test_crud、test_delete_list、
test_validation_and_permission（共用模块里的这几个由 run_tests.py 排除）；test_master、test_connection_failures 在共用
用例里直接写了 127.0.0.1，按同样的断言换成该地址重写。
"""

import unittest

import test_infra_datasource as shared
from e2e_support import env, is_postgres
from test_system_admin import api, ok, tag

SCHEME = "postgresql" if is_postgres() else "mysql"
SERVER_PORT = 5432 if is_postgres() else 3306


def server_jdbc_url(params=None):
    if params is None:
        params = "?sslmode=disable" if is_postgres() else "?useSSL=false&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true"
    return f"jdbc:{SCHEME}://{env('E2E_DB_SERVER_HOST')}:{SERVER_PORT}/{env('E2E_DB_NAME')}{params}"


class PhpDataSourceConfigTest(shared.DataSourceConfigTest):
    @classmethod
    def setUpClass(cls):
        cls._original_jdbc_url = shared.jdbc_url
        shared.jdbc_url = server_jdbc_url

    @classmethod
    def tearDownClass(cls):
        shared.jdbc_url = cls._original_jdbc_url

    def test_master(self):
        master = {"id": 0, "name": "master",
                  "url": f"jdbc:{SCHEME}://{env('E2E_DB_SERVER_HOST')}:{SERVER_PORT}/{env('E2E_DB_NAME')}",
                  "username": env("E2E_DB_USER"), "createTime": None}
        self.assertEqual(api("GET", "/infra/data-source-config/get", query={"id": 0}), ok(master))
        listed = api("GET", "/infra/data-source-config/list")
        self.assertEqual(listed["code"], 0, listed)
        self.assertEqual(listed["data"][0], master)
        self.assertEqual(api("GET", "/infra/data-source-config/get", query={"id": 987654321}), ok(None))

    def test_connection_failures(self):
        for url in ("jdbc:oracle:thin:@127.0.0.1:1521:xe", "jdbc:postgresql://127.0.0.1:1/yudao", "not a url"):
            self.assertEqual(api("POST", "/infra/data-source-config/create", body=shared.save_body("x", url=url)),
                             shared.NOT_OK, url)
        self.assertEqual(api("POST", "/infra/data-source-config/create",
                             body=shared.save_body("x", password="wrong-" + tag())), shared.NOT_OK)
        no_such_db = f"jdbc:{SCHEME}://{env('E2E_DB_SERVER_HOST')}:{SERVER_PORT}/no_such_db_{tag()}"
        self.assertEqual(api("POST", "/infra/data-source-config/create", body=shared.save_body("x", url=no_such_db)),
                         shared.NOT_OK)
        # 对照：同一账号与正确的库名能连上（上面的失败不是因为地址不可达）
        self.assertEqual(api("POST", "/infra/data-source-config/create", body=shared.save_body("ok-" + tag()))["code"], 0)


if __name__ == "__main__":
    unittest.main()
