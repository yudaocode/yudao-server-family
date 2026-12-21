"""原样导入根 SQL 后的第一次创建租户，以及部署脚本 go/deploy/postgresql-after-import.sql（03ec584 复核）。

PostgreSQL 的 system_tenant_seq 在根 SQL 里从 167 开始（START 167、未取号），而种子 system_role 已有 tenant_id 为
167～172 的「租户管理员」角色（system_tenant 只到 166）：不执行部署脚本时，首次经接口创建租户取到 167，报
1_002_002_001「已经存在名为【租户管理员】的角色」并整体回滚、序列照样前移（Java 9be291b8 TenantServiceImpl#createTenant
→ RoleServiceImpl#validateRoleDuplicate 同一路径）；执行后第一次即可创建（原样导入时为 173），种子角色逐列不变，
脚本重复执行不再改动序列，也不回退已超前的序列；部署账号读不到某张带 tenant_id 的表、表上的行级安全策略只放行
部分行、或改不了令牌序列时，预检报错退出，两条序列都不动（afacc0e 复核），修好后完整重跑通过。

两种运行方式：
- `run.sh --db postgresql --raw-import --test-pattern test_tenant_sequence.py`：导入后不执行脚本，三个服务实例启动之后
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
from e2e_support import captcha_enabled, create_admin, is_postgres, request, run_sql, sql_string
from test_auth_login import LOGIN, solve_block_puzzle

TENANT_SEQ = "system_tenant_seq"
TOKEN_SEQ = "system_oauth2_access_token_seq"
SCRIPT = Path(__file__).resolve().parents[2] / "go" / "deploy" / "postgresql-after-import.sql"
SEED_TENANT = 1
DEPLOYER = "e2e_go_seq_deployer"
PROBE_TABLE = "e2e_go_tenant_probe"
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
        "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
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
            "-v", "ON_ERROR_STOP=" + ("1" if sql is not None else "0"), "-h", "127.0.0.1", "-U", user or e2e_support.env("E2E_DB_USER"),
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
        """受限的部署账号：能读全部业务表、对两条序列有 SELECT 与 UPDATE，再逐项收回一种权限或可见性。

        预检在改动任何序列之前报错：读不到一张自定义表（整表或 tenant_id 列）；表启用了行级安全策略、账号只看得到放行的
        行（afacc0e 独立实跑：修订前照报成功、序列落在可见部分的最大值）；令牌序列缺 UPDATE（修订前租户序列已前移、
        令牌序列未动）。每种都核对两条序列分别未动，修好后完整重跑通过、再跑不变；策略始终保持启用。
        """
        low, used, password = tenant + 1, tenant + 1000, "e2e" + secrets.token_hex(16)
        self.addCleanup(pg, f"DROP TABLE IF EXISTS {PROBE_TABLE}; DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles "
                            f"WHERE rolname = '{DEPLOYER}') THEN EXECUTE 'DROP OWNED BY {DEPLOYER}'; "
                            f"EXECUTE 'DROP ROLE {DEPLOYER}'; END IF; END $$;")
        pg(f"CREATE TABLE {PROBE_TABLE} (id bigint PRIMARY KEY, tenant_id bigint NOT NULL); "
           f"INSERT INTO {PROBE_TABLE} VALUES (1, {low}), (2, {used}); "
           f"CREATE ROLE {DEPLOYER} LOGIN PASSWORD '{password}'; "
           f"GRANT USAGE ON SCHEMA public TO {DEPLOYER}; "
           f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {DEPLOYER}; "
           f"REVOKE SELECT ON {PROBE_TABLE} FROM {DEPLOYER}; "
           f"GRANT SELECT, UPDATE ON SEQUENCE {TENANT_SEQ}, {TOKEN_SEQ} TO {DEPLOYER};")

        def deploy():
            return run_script(user=DEPLOYER, password=password)

        def assert_refused(problem):
            """预检报错：列出问题、声明未改动任何序列，两条序列分别保持原状。"""
            states = sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)
            ok, output = deploy()
            self.assertFalse(ok, output)
            self.assertIn(f"部署账号 {DEPLOYER} 看不到完整的行集或改不了序列，未改动任何序列：", output)
            self.assertIn(problem, output)
            self.assertIn("修好后完整重跑本脚本", output)
            self.assertEqual(sequence_state(TENANT_SEQ), states[0])
            self.assertEqual(sequence_state(TOKEN_SEQ), states[1])
            return output

        # 1. 读不到自定义表的 tenant_id 列（整表、只授 id 列）：租户序列落后于该表的编号，预检拒绝、不动
        self.assertLess(next_value(sequence_state(TENANT_SEQ)), used)
        for grant in (None, f"GRANT SELECT (id) ON {PROBE_TABLE} TO {DEPLOYER};"):
            if grant:
                pg(grant)
            assert_refused(f"表 {PROBE_TABLE} 的 tenant_id 列不能读（缺 SELECT 权限）")

        # 2. 有 SELECT，但表启用了行级安全策略、部署账号只看得到 tenant_id = low 的行：预检拒绝，不关闭策略
        pg(f"GRANT SELECT ON {PROBE_TABLE} TO {DEPLOYER}; "
           f"ALTER TABLE {PROBE_TABLE} ENABLE ROW LEVEL SECURITY; "
           f"CREATE POLICY e2e_go_probe_visible ON {PROBE_TABLE} FOR SELECT TO {DEPLOYER} USING (tenant_id = {low});")
        ok, visible = run_script(sql=f"SELECT MAX(tenant_id) FROM {PROBE_TABLE};", user=DEPLOYER, password=password)
        self.assertTrue(ok, visible)
        self.assertEqual(visible.strip(), str(low), "策略应只放行 low 一行")
        self.assertEqual(pg(f"SELECT MAX(tenant_id) FROM {PROBE_TABLE};"), [[str(used)]])
        rls_output = assert_refused(f"表 {PROBE_TABLE} 启用了行级安全策略，当前账号只看得到策略放行的行")
        self.assertIn("BYPASSRLS", rls_output)
        rls_state = ("1", "1")
        self.assertEqual(tuple(pg(f"SELECT relrowsecurity, (SELECT COUNT(*) FROM pg_policy WHERE polrelid = c.oid) "
                                  f"FROM pg_class c WHERE oid = '{PROBE_TABLE}'::regclass;")[0]), rls_state)
        # 部署方的处理：给部署账号 BYPASSRLS（或换表的所有者、超级用户执行），策略照旧启用
        pg(f"ALTER ROLE {DEPLOYER} BYPASSRLS;")
        ok, output = deploy()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        self.assertEqual(tuple(pg(f"SELECT relrowsecurity, (SELECT COUNT(*) FROM pg_policy WHERE polrelid = c.oid) "
                                  f"FROM pg_class c WHERE oid = '{PROBE_TABLE}'::regclass;")[0]), rls_state)
        evidence("tenant-seq rls", visible=low, used=used, refused=rls_output.strip().replace("\n", " | "))

        # 不靠命令行的 ON_ERROR_STOP，跨 schema 的分区不能从租户序列校准里静默消失。
        schema = "e2e_partition_" + self.suffix
        self.addCleanup(pg, f"DROP SCHEMA IF EXISTS {schema} CASCADE;")
        pg(f"CREATE SCHEMA {schema}; "
           f"CREATE TABLE {schema}.records (tenant_id bigint) PARTITION BY RANGE (tenant_id); "
           f"CREATE TABLE public.e2e_partition PARTITION OF {schema}.records DEFAULT; "
           f"INSERT INTO public.e2e_partition VALUES ({used + 1});")
        assert_refused("分区 e2e_partition 的根表")
        pg(f"DROP SCHEMA {schema} CASCADE;")

        # 3. 末尾核对单独执行：序列被推回到已用编号之下时报错
        script = SCRIPT.read_text(encoding="utf-8")
        check = script[script.index("-- 核对：按与上面相同的候选重扫"):]
        pg(f"SELECT setval('{TENANT_SEQ}', 10);")
        ok, output = run_script(sql=check, user=DEPLOYER, password=password)
        self.assertFalse(ok, output)
        self.assertRegex(output, re.escape("system_tenant_seq 的下一个值 11 不大于已用的租户编号 ") + str(used))

        # 4. 两条序列都落后（两张令牌表各有越过令牌序列的行，刷新令牌表的更高），令牌序列缺 UPDATE：预检拒绝，
        #    租户序列不会先被推进；补授权后完整重跑，两条都推到各自的已用编号（令牌取两表最大），再跑不变
        token_base = next_value(sequence_state(TOKEN_SEQ)) + 1000
        access_id, refresh_id = token_base, token_base + 500
        token = "e2etseq" + secrets.token_hex(12)
        self.addCleanup(pg, f"DELETE FROM system_oauth2_access_token WHERE refresh_token = '{token}'; "
                            f"DELETE FROM system_oauth2_refresh_token WHERE refresh_token = '{token}';")
        pg(f"INSERT INTO system_oauth2_refresh_token (id, user_id, refresh_token, user_type, client_id, expires_time, "
           f"tenant_id) VALUES ({refresh_id}, 1, '{token}', 2, 'default', LOCALTIMESTAMP + INTERVAL '1 day', {SEED_TENANT}); "
           f"INSERT INTO system_oauth2_access_token (id, user_id, user_type, user_info, access_token, refresh_token, "
           f"client_id, expires_time, tenant_id) VALUES ({access_id}, 1, 2, '{{}}', '{token}a', '{token}', 'default', "
           f"LOCALTIMESTAMP + INTERVAL '30 minutes', {SEED_TENANT}); "
           f"REVOKE UPDATE ON SEQUENCE {TOKEN_SEQ} FROM {DEPLOYER};")
        self.assertEqual(sequence_state(TENANT_SEQ), ("10", "1"))
        partial_output = assert_refused(f"序列 {TOKEN_SEQ} 缺 UPDATE 权限")
        self.assertEqual(sequence_state(TENANT_SEQ), ("10", "1"), "租户序列不应先于令牌序列被推进")
        pg(f"GRANT UPDATE ON SEQUENCE {TOKEN_SEQ} TO {DEPLOYER};")
        ok, output = deploy()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        self.assertEqual(sequence_state(TOKEN_SEQ), (str(refresh_id), "1"))
        states = sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)
        ok, output = deploy()
        self.assertTrue(ok, output)
        self.assertEqual((sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)), states)
        evidence("tenant-seq partial", probe_used=used, access_id=access_id, refresh_id=refresh_id,
                 refused=partial_output.strip().replace("\n", " | "), after=states)


if __name__ == "__main__":
    unittest.main()
