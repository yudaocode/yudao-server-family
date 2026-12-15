"""PostgreSQL 滚动启动的序列检查回归：用本轮被测的服务可执行文件另起真实进程（MySQL 用自增列，不检查序列，跳过）。

对应 456d65b 独立验收的实测问题（健康实例 30 次刷新期间顺序启动的 6 个新实例都误报共用令牌序列落后并退出；只授
序列 USAGE 的账号能 nextval 却启动失败），16cd417 改为先读各表最大编号再读序列、无 SELECT 时读 pg_sequences：
- 只授业务表读写与序列 USAGE 的账号启动成功；
- 本轮服务连续刷新令牌期间，顺序启动 6 个新实例都成功、不误报，刷新全部成功；
- 序列确实落后时新实例报错退出（提示部署脚本），恢复序列后启动成功。

新实例与 run.sh 一样只拿白名单环境，监听 127.0.0.1:0，就绪即停止；临时账号与口令是现场生成的占位值，结束时删除。
"""

import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from e2e_support import _docker, env, is_postgres, request, run_sql, server_env
from test_auth_login import login, tenant_headers

_SEQUENCE = "system_oauth2_access_token_seq"


def _host_port(container, port):
    return _docker("port", container, port).splitlines()[0].rsplit(":", 1)[1]


class RollingStartTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not is_postgres():
            raise unittest.SkipTest("MySQL 用自增列，启动时不检查序列")
        cls.bin = env("E2E_SERVER_BIN")
        db_port = _host_port(env("E2E_DB_CONTAINER"), "5432/tcp")
        cls.db_host = f"127.0.0.1:{db_port}/{env('E2E_DB_NAME')}"
        redis_port = _host_port(env("E2E_REDIS_CONTAINER"), "6379/tcp")
        cls.redis_url = f"redis://:{env('E2E_REDIS_PASSWORD')}@127.0.0.1:{redis_port}/0"
        cls.home = tempfile.mkdtemp(prefix="yudao-e2e-roll-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.home, ignore_errors=True)

    def start(self, user, password):
        """另起一个实例：监听即返回 ready；退出时按日志归类。"""
        log_path = os.path.join(self.home, f"server-{secrets.token_hex(4)}.log")
        environment = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.home, "LANG": os.environ.get("LANG", "C.UTF-8"),
            "RUST_LOG": "info", "YUDAO_SERVER_ADDR": "127.0.0.1:0",
            "YUDAO_DATABASE_URL": f"postgres://{user}:{password}@{self.db_host}",
            "YUDAO_REDIS_URL": self.redis_url, **server_env(),
        }
        with open(log_path, "w", encoding="utf-8") as log:
            process = subprocess.Popen([self.bin], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       env=environment)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                with open(log_path, encoding="utf-8", errors="replace") as log:
                    text = log.read()
                if "开始监听" in text:
                    return "ready", text
                if process.poll() is not None:
                    if f"主键序列 {_SEQUENCE}" in text:
                        return "sequence-guard", text
                    return ("denied" if "permission denied" in text else "other-exit"), text
                time.sleep(0.05)
            return "timeout", ""
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)

    def test_rolling_start(self):
        owner, owner_password = env("E2E_DB_USER"), env("E2E_DB_PASSWORD")
        role, role_password = "rust_e2e_roll_" + secrets.token_hex(4), secrets.token_hex(12)
        run_sql(f"CREATE ROLE {role} LOGIN PASSWORD '{role_password}'; GRANT USAGE ON SCHEMA public TO {role}; "
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}; "
                f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {role};")
        try:
            self.assertEqual(run_sql(f"SELECT has_sequence_privilege('{role}', '{_SEQUENCE}', 'USAGE'), "
                                     f"has_sequence_privilege('{role}', '{_SEQUENCE}', 'SELECT');"), [["t", "f"]])
            state, text = self.start(role, role_password)
            self.assertEqual(state, "ready", text[-2000:])
        finally:
            run_sql(f"DROP OWNED BY {role}; DROP ROLE {role};")

        # 本轮服务连续刷新令牌（每次取两次共用序列），期间顺序启动 6 个新实例
        refresh = login()["data"]["refreshToken"]
        headers = tenant_headers()
        outcomes = []

        def issue():
            for _ in range(30):
                body = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh, headers=headers)
                outcomes.append(body["code"])
                time.sleep(0.04)

        worker = threading.Thread(target=issue)
        worker.start()
        states = [self.start(owner, owner_password) for _ in range(6)]
        worker.join()
        self.assertEqual(outcomes, [0] * 30)
        self.assertEqual([state for state, _ in states], ["ready"] * 6, [text[-1000:] for _, text in states])

        # 序列确实落后：新实例报错退出；恢复后启动成功
        last_value, is_called = run_sql(f"SELECT last_value, is_called FROM {_SEQUENCE};")[0]
        run_sql(f"SELECT setval('{_SEQUENCE}', 1, false);")
        try:
            state, text = self.start(owner, owner_password)
            self.assertEqual(state, "sequence-guard", text[-2000:])
            self.assertIn("rust/deploy/postgresql-after-import.sql", text)
        finally:
            run_sql(f"SELECT setval('{_SEQUENCE}', {last_value}, {'true' if is_called == 't' else 'false'});")
        state, text = self.start(owner, owner_password)
        self.assertEqual(state, "ready", text[-2000:])
