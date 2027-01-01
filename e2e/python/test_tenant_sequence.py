"""原样导入根 SQL 后的第一次创建租户，以及部署脚本 python/deploy/postgresql-after-import.sql（03ec584 复核）。

沿用 e2e/go/test_tenant_sequence.py（同一 Java 基线），只换脚本路径与本轮临时对象的名称。

PostgreSQL 的 system_tenant_seq 在根 SQL 里从 167 开始（START 167、未取号），而种子 system_role 已有 tenant_id 为
167～172 的「租户管理员」角色（system_tenant 只到 166）：不执行部署脚本时，首次经接口创建租户取到 167，报
1_002_002_001「已经存在名为【租户管理员】的角色」并整体回滚、序列照样前移（Java 9be291b8 TenantServiceImpl#createTenant
→ RoleServiceImpl#validateRoleDuplicate 同一路径）；执行后第一次即可创建（原样导入时为 173），种子角色逐列不变，
脚本重复执行不再改动序列，也不回退已超前的序列；部署账号读不到某张带 tenant_id 的表时报错退出、不静默跳过。

两种运行方式：
- `run.sh --db postgresql --raw-import --pattern test_tenant_sequence.py`：导入后不执行脚本，三个服务实例启动之后
  序列仍是根 SQL 的 (167, 未取号)——服务启动不改库；用例在这个原样状态上首建失败、执行脚本后首建取 173。
- 普通运行（run.sh 导入后已执行脚本）：先核对序列已越过已用编号，再把序列摆回 (167, 未取号) 走同样的步骤。
MySQL 的 AUTO_INCREMENT 为 173，只核对第一次创建成功、编号越过种子角色的租户编号、种子角色不变。

操作者为种子系统租户 1 下现场建的超级管理员（直接写库：用户、角色取各自的序列，不取租户序列）；不用
e2e_support.root_admin（它直接写库建租户，PostgreSQL 上会从 system_tenant_seq 取号、改动原样状态）。
"""

import os
import re
import secrets
import sys
import unittest
from pathlib import Path

import e2e_support
from e2e_support import (
    captcha_enabled,
    create_admin,
    is_postgres,
    request,
    run_sql,
    sql_string,
)
from test_auth_login import LOGIN, solve_block_puzzle

TENANT_SEQ = "system_tenant_seq"
TOKEN_SEQ = "system_oauth2_access_token_seq"
SCRIPT = Path(__file__).resolve().parents[2] / "python" / "deploy" / "postgresql-after-import.sql"
SEED_TENANT = 1
DEPLOYER = "e2e_py_seq_deployer"
PROBE_TABLE = "e2e_py_tenant_probe"
DUPLICATE_ROLE = {"code": 1002002001, "data": None, "msg": "已经存在名为【租户管理员】的角色"}


def evidence(name, **values):
    print(f"[evidence] {name} " + " ".join(f"{key}={value}" for key, value in values.items()), file=sys.stderr)


def pg(sql):
    return run_sql(sql, rewrite=False)


def sequence_state(sequence):
    """序列的 (last_value, is_called)，is_called 为 '1'/'0'。"""
    return tuple(pg(f"SELECT last_value, is_called FROM {sequence};")[0])


def next_value(state):
    return int(state[0]) + (1 if state[1] == "1" else 0)


def used_tenant_id():
    """system_tenant 与所有带整数 tenant_id 列的表里已用的最大租户编号（同部署脚本的候选）。"""
    tables = [row[0] for row in pg(
        "SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid "
        "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') "
        "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid) "
        "AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped "
        "AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype) ORDER BY 1;")]
    parts = ["SELECT COALESCE(MAX(id), 0) AS m FROM system_tenant"]
    parts += [f'SELECT COALESCE(MAX(tenant_id), 0) FROM "{table}"' for table in tables]
    return int(pg("SELECT MAX(m) FROM (" + " UNION ALL ".join(parts) + ") t;")[0][0])


def run_script(sql=None, user=None, password=None):
    """在本轮库执行部署脚本（默认全文），返回 (成功与否, psql 的输出与错误)。user 为空时用本轮账号。"""
    try:
        output = e2e_support._docker(
            "exec", "-i", "-e", "PGPASSWORD", e2e_support.env("E2E_DB_CONTAINER"), "psql", "-X", "-q", "-A", "-t",
            "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", user or e2e_support.env("E2E_DB_USER"),
            "-d", e2e_support.env("E2E_DB_NAME"), "-f", "-",
            input_bytes=(sql if sql is not None else SCRIPT.read_text(encoding="utf-8")).encode("utf-8"),
            extra_env={"PGPASSWORD": password or e2e_support.env("E2E_DB_PASSWORD")},
        )
        return True, output
    except RuntimeError as error:
        return False, str(error)


def seeded_roles():
    """种子里租户 167～172 的角色，逐列比较（含逻辑删除与更新时间）。"""
    return run_sql("SELECT id, tenant_id, name, code, status, deleted + 0, updater, update_time FROM system_role "
                   "WHERE tenant_id BETWEEN 167 AND 172 ORDER BY id;")


def count(sql):
    return int(run_sql(sql)[-1][0])


class TenantSequenceTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        suffix = secrets.token_hex(4)
        self.suffix = suffix
        username, password = "e2eseqop" + suffix, "Pw" + secrets.token_hex(6)
        create_admin(SEED_TENANT, username, password)
        body = {"username": username, "password": password, "rememberMe": True, "tenantName": "x"}
        if captcha_enabled():
            body["captchaVerification"] = solve_block_puzzle()
        login = request("POST", LOGIN, headers={"tenant-id": str(SEED_TENANT)}, body=body)
        self.assertEqual(login["code"], 0, login)
        self.headers = {"tenant-id": str(SEED_TENANT), "Authorization": "Bearer " + login["data"]["accessToken"]}
        package = request("POST", "/admin-api/system/tenant-package/create", headers=self.headers,
                          body={"name": "e2e-seq-" + suffix, "status": 0, "menuIds": []})
        self.assertEqual(package["code"], 0, package)
        self.package_id = package["data"]

    def create_tenant(self, label):
        name, username = f"e2e-tenant-seq-{label}-{self.suffix}", f"e2eseq{label}{self.suffix}"
        body = request("POST", "/admin-api/system/tenant/create", headers=self.headers, body={
            "name": name, "contactName": "e2e", "status": 0, "websites": [], "packageId": self.package_id,
            "expireTime": 4070908800000, "accountCount": 5, "username": username, "password": "pass1234"})
        return body, name, username

    def assert_created(self, body, name, roles_before):
        self.assertEqual(body["code"], 0, body)
        tenant = int(body["data"])
        self.assertGreater(tenant, 172)
        self.assertEqual(run_sql(f"SELECT id FROM system_tenant WHERE name = {sql_string(name)};"), [[str(tenant)]])
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_role WHERE tenant_id = {tenant} AND code = 'tenant_admin';"),
                         1)
        self.assertEqual(seeded_roles(), roles_before, "种子角色应保持不变")
        return tenant

    def test_tenant_sequence_after_import(self):
        roles_before = seeded_roles()
        self.assertEqual(len(roles_before), 6, roles_before)
        self.assertEqual(sorted({row[3] for row in roles_before}), ["tenant_admin"])
        if not is_postgres():
            body, name, _ = self.create_tenant("a")
            tenant = self.assert_created(body, name, roles_before)
            evidence("tenant-seq mysql", first_tenant=tenant)
            return

        self.assertEqual(count("SELECT COUNT(*) FROM system_tenant WHERE id BETWEEN 167 AND 172;"), 0)
        # 1. 原样导入的状态：序列下一个值 167
        initial = sequence_state(TENANT_SEQ)
        if os.environ.get("E2E_RAW_IMPORT") == "1":
            # 三个服务实例已经启动并接受过请求，序列仍是根 SQL 的原样：启动不改库
            self.assertEqual(initial, ("167", "0"))
            evidence("tenant-seq raw-import", state=initial, used=used_tenant_id())
        else:
            # run.sh 导入后、服务启动前已执行部署脚本：下一个值越过种子的 172。之后别的用例可能直接写库留下合成的
            # tenant_id（如 999999），所以不和此刻的已用编号比较（脚本只保证执行那一刻）；这里摆回原样
            self.assertGreater(next_value(initial), 172, initial)
            pg(f"SELECT setval('{TENANT_SEQ}', 167, false);")
            evidence("tenant-seq reset", before=initial)
        failed, name, username = self.create_tenant("raw")
        self.assertEqual(failed, DUPLICATE_ROLE)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
        self.assertEqual(sequence_state(TENANT_SEQ), ("167", "1"))
        evidence("tenant-seq raw-create", response=failed)

        # 2. 执行部署脚本：序列推到已用的最大租户编号（含种子角色的 172）
        used = used_tenant_id()
        self.assertGreaterEqual(used, 172)
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        evidence("tenant-seq script", used=used, output=output.strip().replace("\n", " | "))

        # 3. 第一次创建即成功，编号为已用的最大编号 + 1（原样导入时为 173）
        body, name, _ = self.create_tenant("a")
        tenant = self.assert_created(body, name, roles_before)
        self.assertEqual(tenant, used + 1)
        if os.environ.get("E2E_RAW_IMPORT") == "1":
            self.assertEqual(tenant, 173)
        evidence("tenant-seq first-create", tenant=tenant)

        # 4. 重复执行：序列已越过已用编号，两条序列都不再改动
        tenant_state, token_state = sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)
        self.assertEqual(tenant_state, (str(tenant), "1"))
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), tenant_state)
        self.assertEqual(sequence_state(TOKEN_SEQ), token_state)

        # 5. 序列已超前（如其它实例取过号）时不回退
        ahead, token_ahead = tenant + 50, int(token_state[0]) + 50
        pg(f"SELECT setval('{TENANT_SEQ}', {ahead}); SELECT setval('{TOKEN_SEQ}', {token_ahead});")
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(ahead), "1"))
        self.assertEqual(sequence_state(TOKEN_SEQ), (str(token_ahead), "1"))
        body, name, _ = self.create_tenant("b")
        self.assertEqual(self.assert_created(body, name, roles_before), ahead + 1)
        evidence("tenant-seq ahead", tenant_seq=ahead, token_seq=token_ahead, next_tenant=ahead + 1)

        # 6. 受限的部署账号读不到某张带 tenant_id 的自定义表：报错退出，不静默跳过
        self.restricted_deployer(ahead + 1)
        self.assertEqual(seeded_roles(), roles_before, "种子角色应保持不变")

    def restricted_deployer(self, tenant):
        """部署账号能读全部业务表、对两条序列有 SELECT 与 UPDATE，唯独读不到一张自定义表（整表或 tenant_id 列）。"""
        used, password = tenant + 1000, "e2e" + secrets.token_hex(16)
        self.addCleanup(pg, f"DROP TABLE IF EXISTS {PROBE_TABLE}; DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles "
                            f"WHERE rolname = '{DEPLOYER}') THEN EXECUTE 'DROP OWNED BY {DEPLOYER}'; "
                            f"EXECUTE 'DROP ROLE {DEPLOYER}'; END IF; END $$;")
        pg(f"CREATE TABLE {PROBE_TABLE} (id bigint PRIMARY KEY, tenant_id bigint NOT NULL); "
           f"INSERT INTO {PROBE_TABLE} VALUES (1, {used}); "
           f"CREATE ROLE {DEPLOYER} LOGIN PASSWORD '{password}'; "
           f"GRANT USAGE ON SCHEMA public TO {DEPLOYER}; "
           f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {DEPLOYER}; "
           f"REVOKE SELECT ON {PROBE_TABLE} FROM {DEPLOYER}; "
           f"GRANT SELECT, UPDATE ON SEQUENCE {TENANT_SEQ}, {TOKEN_SEQ} TO {DEPLOYER};")
        before = sequence_state(TENANT_SEQ)
        for grant in (None, f"GRANT SELECT (id) ON {PROBE_TABLE} TO {DEPLOYER};"):
            if grant:
                pg(grant)
            ok, output = run_script(user=DEPLOYER, password=password)
            self.assertFalse(ok, output)
            self.assertIn("permission denied", output)
            self.assertIn(PROBE_TABLE, output)
            self.assertEqual(sequence_state(TENANT_SEQ), before)
        pg(f"GRANT SELECT ON {PROBE_TABLE} TO {DEPLOYER};")
        ok, output = run_script(user=DEPLOYER, password=password)
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        # 末尾核对单独执行：序列被推回到已用编号之下时报错
        script = SCRIPT.read_text(encoding="utf-8")
        check = script[script.index("-- 核对"):]
        pg(f"SELECT setval('{TENANT_SEQ}', 10);")
        ok, output = run_script(sql=check, user=DEPLOYER, password=password)
        self.assertFalse(ok, output)
        self.assertRegex(output, re.escape("system_tenant_seq 的下一个值 11 不大于已用的租户编号 ") + str(used))
        ok, output = run_script(user=DEPLOYER, password=password)
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        evidence("tenant-seq restricted-deployer", probe_used=used)
        self.row_security(password)
        self.partial_privilege(password)

    def row_security(self, password):
        """部署账号对自定义表有 SELECT，但行级安全只放出低位的行（5cf1aca 的 Rust、.NET 实跑：只见 101，所有者可见
        9001，原脚本退出 0、租户序列推得不够）。脚本报错、列出该表，两条序列都不变，行级安全保持开启；表所有者执行时
        推到高位。"""
        hidden = used_tenant_id() + 9001
        pg(f"INSERT INTO {PROBE_TABLE} VALUES (2, 101), (3, {hidden}); "
           f"ALTER TABLE {PROBE_TABLE} ENABLE ROW LEVEL SECURITY; "
           f"CREATE POLICY e2e_py_seq_low ON {PROBE_TABLE} FOR SELECT TO {DEPLOYER} USING (tenant_id < {hidden});")
        pg(f"SELECT setval('{TENANT_SEQ}', 10);")
        before = (sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ))
        self.assertEqual(before[0], ("10", "1"))
        visible = pg(f"SET ROLE {DEPLOYER}; SELECT MAX(tenant_id) FROM {PROBE_TABLE};")
        self.assertLess(int(visible[-1][0]), hidden)
        ok, output = run_script(user=DEPLOYER, password=password)
        self.assertFalse(ok, output)
        self.assertIn("受行级安全限制", output)
        self.assertIn(PROBE_TABLE, output)
        self.assertEqual((sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)), before)
        self.assertEqual(pg(f"SELECT relrowsecurity FROM pg_class WHERE relname = '{PROBE_TABLE}';"), [["1"]])
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(hidden), "1"))
        evidence("tenant-seq row-security", visible=visible[-1][0], hidden=hidden, owner_after=hidden)
        pg(f"DELETE FROM {PROBE_TABLE} WHERE id IN (2, 3); ALTER TABLE {PROBE_TABLE} DISABLE ROW LEVEL SECURITY; "
           f"DROP POLICY e2e_py_seq_low ON {PROBE_TABLE};")

    def partial_privilege(self, password):
        """两条序列都落后、令牌序列没有 UPDATE：在任何 setval 之前报错，租户序列也不前移（原脚本分两段，租户序列先被
        推进）；补上权限后连续执行两次都成功，第二次不改。"""
        used = used_tenant_id()
        token_used = int(pg("SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token), "
                            "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));")[0][0])
        self.assertGreater(token_used, 1)
        pg(f"REVOKE UPDATE ON SEQUENCE {TOKEN_SEQ} FROM {DEPLOYER}; "
           f"SELECT setval('{TENANT_SEQ}', 10); SELECT setval('{TOKEN_SEQ}', 1);")
        ok, output = run_script(user=DEPLOYER, password=password)
        self.assertFalse(ok, output)
        self.assertIn(f"{TOKEN_SEQ} 需要前移到 {token_used}", output)
        self.assertEqual((sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)), (("10", "1"), ("1", "1")))
        pg(f"GRANT UPDATE ON SEQUENCE {TOKEN_SEQ} TO {DEPLOYER};")
        for _ in range(2):
            ok, output = run_script(user=DEPLOYER, password=password)
            self.assertTrue(ok, output)
            self.assertEqual((sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)),
                             ((str(used), "1"), (str(token_used), "1")))
        evidence("tenant-seq partial-privilege", tenant_used=used, token_used=token_used)


if __name__ == "__main__":
    unittest.main()
