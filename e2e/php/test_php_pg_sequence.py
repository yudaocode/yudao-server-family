"""PostgreSQL 原样导入根 SQL 后的序列：PHP 的校准脚本 php/deploy/postgresql-after-import.sql 与只读启动诊断。

原样脚本的 system_tenant_seq 从 167 开始（未取号），而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色
（system_tenant 只到 166）：不执行校准脚本时，首次经接口创建租户取到 167，报 1_002_002_001「已经存在名为【租户管理员】的
角色」并整体回滚、序列照样前移（固定 Java 9be291b8 在同一份原样脚本上实测同样回滚，属于部署前提）；执行后第一次即可创建
（原样导入时为 173），种子角色逐列不变，脚本重复执行不再改动序列，也不回退已超前的序列。`php think yudao:db-check`
（在调度进程容器里执行，同一份配置）在序列落后时以 1 退出、写明影响与校准命令，校准后以 0 退出；调度进程启动时同样检查，
落后只记警告、照常启动。步骤与 Rust、Go 的同类用例相同。读不全时不算通过（复核 5cf1aca）：受限账号读不到序列的下一个值、
或候选表对账号启用了行级安全时 db-check 以 2 退出，校准脚本在行级安全下报错退出、不动序列（test_restricted_role_and_row_security）。

两种运行方式：
- `run.sh --db postgresql --raw-import test_php_pg_sequence`：导入后不执行脚本，服务启动之后序列仍是根 SQL 的
  (167, 未取号)——启动只读、不改库；用例在这个原样状态上诊断报落后、首建失败，执行脚本后诊断通过、首建取 173。
- 普通运行（run.sh 导入后已执行脚本）：先核对序列已越过种子的 172、诊断结论与当时的已用编号一致（同一轮先跑的模块留下
  更大的租户编号时如实报落后），再把序列摆回 (167, 未取号) 走同样的步骤。
MySQL 的 AUTO_INCREMENT 为 173：只核对第一次创建成功、编号越过种子角色的租户编号、种子角色不变，诊断不检查序列。

操作者为种子系统租户 1 下现场建的超级管理员（直接写库：用户、角色取各自的序列，不取租户序列）；不用
e2e_support.root_admin（它直接写库建租户，PostgreSQL 上会从 system_tenant_seq 取号、改动原样状态）。
"""

import os
import secrets
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path

import e2e_support
from support.fixtures import _DOCKER_ENV_BLOCKLIST
from e2e_support import captcha_enabled, create_admin, is_postgres, request, run_sql, sql_string
from test_auth_login import LOGIN, solve_block_puzzle

TENANT_SEQ = "system_tenant_seq"
TOKEN_SEQ = "system_oauth2_access_token_seq"
SCRIPT = Path(__file__).resolve().parents[2] / "php" / "deploy" / "postgresql-after-import.sql"
SCRIPT_HINT = "php/deploy/postgresql-after-import.sql"
SCHEDULER = os.environ.get("E2E_JOB_SCHEDULER_CONTAINER", "")
RAW_IMPORT = os.environ.get("E2E_RAW_IMPORT") == "1"
SEED_TENANT = 1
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


def tenant_tables():
    """带整数 tenant_id 列的表（同校准脚本的候选）。"""
    return [row[0] for row in pg(
        "SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid "
        "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND (NOT c.relispartition "
        "OR (SELECT root.relnamespace FROM pg_catalog.pg_class root WHERE root.oid = pg_catalog.pg_partition_root(c.oid)) <> n.oid) "
        "AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped "
        "AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype) ORDER BY 1;")]


def used_tenant_id():
    """system_tenant 与所有带整数 tenant_id 列的表里已用的最大租户编号（同校准脚本的候选）。"""
    parts = ["SELECT COALESCE(MAX(id), 0) AS m FROM system_tenant"]
    parts += [f'SELECT COALESCE(MAX(tenant_id), 0) FROM "{table}"' for table in tenant_tables()]
    return int(pg("SELECT MAX(m) FROM (" + " UNION ALL ".join(parts) + ") t;")[0][0])


def used_token_id():
    return int(pg("SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token), "
                  "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));")[0][0])


def run_script(user=None, password=None):
    """执行校准脚本全文（缺省用本轮账号），返回 (成功与否, psql 的输出与错误)。"""
    try:
        output = e2e_support._docker(
            "exec", "-i", "-e", "PGPASSWORD", e2e_support.env("E2E_DB_CONTAINER"), "psql", "-X", "-q", "-A", "-t",
            "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", user or e2e_support.env("E2E_DB_USER"),
            "-d", e2e_support.env("E2E_DB_NAME"), "-f", "-",
            input_bytes=SCRIPT.read_bytes(), extra_env={"PGPASSWORD": password or e2e_support.env("E2E_DB_PASSWORD")},
        )
        return True, output
    except RuntimeError as error:
        return False, str(error)


def docker_result(*args):
    """执行 docker 命令，返回 (退出码, 标准输出与标准错误)。"""
    environment = {key: value for key, value in os.environ.items() if key not in _DOCKER_ENV_BLOCKLIST}
    result = subprocess.run(["docker", "--context", e2e_support.env("E2E_DOCKER_CONTEXT"), *args],
                            env=environment, capture_output=True, check=False, timeout=60)
    return result.returncode, (result.stdout + result.stderr).decode("utf-8", "replace")


def db_check(user=None, password=None):
    """在调度进程容器里执行 yudao:db-check；给了账号时只换 YUDAO_DATABASE_URL 的用户名与密码（主机、库名不变）。"""
    if user is None:
        return docker_result("exec", SCHEDULER, "php", "think", "yudao:db-check")
    code, url = docker_result("exec", SCHEDULER, "printenv", "YUDAO_DATABASE_URL")
    assert code == 0, url
    parts = urllib.parse.urlsplit(url.strip())
    netloc = f"{urllib.parse.quote(user)}:{urllib.parse.quote(password)}@{parts.hostname}:{parts.port}"
    return docker_result("exec", "-e", "YUDAO_DATABASE_URL=" + urllib.parse.urlunsplit(parts._replace(netloc=netloc)),
                         SCHEDULER, "php", "think", "yudao:db-check")


def seeded_roles():
    """种子里租户 167～172 的角色，逐列比较（含逻辑删除与更新时间）。"""
    return run_sql("SELECT id, tenant_id, name, code, status, deleted + 0, updater, update_time FROM system_role "
                   "WHERE tenant_id BETWEEN 167 AND 172 ORDER BY id;")


def count(sql):
    return int(run_sql(sql)[-1][0])


class TenantSequenceTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.assertTrue(SCHEDULER, "需要 run.sh 传入调度进程容器")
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

    def assert_lagging(self, used):
        code, output = db_check()
        evidence("db-check lagging", code=code, output=output.strip().replace("\n", " | "))
        self.assertEqual(code, 1, output)
        self.assertIn(f"落后 system_tenant_seq：下一个值 167 不大于已用编号 {used}", output)
        self.assertIn("1_002_002_001", output)
        self.assertIn(f"psql -X -v ON_ERROR_STOP=1 -d <库名> -f {SCRIPT_HINT}", output)

    def test_restricted_role_and_row_security(self):
        """复核 5cf1aca：读不全时不算通过。受限账号读不到序列的下一个值、或候选表对账号启用了行级安全时，db-check 以 2
        退出（原先以 0 退出、或按可见的行报正常）；校准脚本在行级安全下报错退出、不动序列（原先按可见的行把序列推到偏小的值）。
        用现场建的非超级用户账号；行级安全加在种子 system_role 上，只对这个账号放行租户编号小于 167 的行（种子 167～172 的
        角色看不到），服务账号是表的属主、不受影响。结束时撤掉策略、删掉账号、序列恢复原状。"""
        if not is_postgres():
            self.skipTest("MySQL 用自增列，诊断不检查序列")
        role, password = "e2e_seq_ro_" + self.suffix, "Pw" + secrets.token_hex(8)
        schema = pg("SELECT current_schema();")[0][0]
        tenant_state, token_state = sequence_state(TENANT_SEQ), sequence_state(TOKEN_SEQ)
        used = used_tenant_id()
        pg(f"CREATE ROLE {role} LOGIN PASSWORD '{password}'; GRANT USAGE ON SCHEMA \"{schema}\" TO {role}; "
           f"GRANT SELECT ON ALL TABLES IN SCHEMA \"{schema}\" TO {role}; "
           f"GRANT USAGE ON SEQUENCE {TENANT_SEQ}, {TOKEN_SEQ} TO {role};")
        try:
            # 1. 只有序列的 USAGE、租户序列未取号且落后：读不到下一个值，未判断，以 2 退出；诊断不推进序列
            pg(f"SELECT setval('{TENANT_SEQ}', 167, false);")
            code, output = db_check(role, password)
            evidence("db-check usage-only", code=code, output=output.strip().replace("\n", " | "))
            self.assertEqual(code, 2, output)
            self.assertIn("未判断 system_tenant_seq：读不到下一个值（账号只有该序列的 USAGE 权限且序列未取过号，分不清下一个值），"
                          f"已用编号 {used}，未判断", output)
            self.assertEqual(sequence_state(TENANT_SEQ), ("167", "0"))
            # 2. 再给序列的 SELECT（与 setval 要的 UPDATE）：读得到下一个值，报落后，以 1 退出
            pg(f"GRANT SELECT, UPDATE ON SEQUENCE {TENANT_SEQ}, {TOKEN_SEQ} TO {role};")
            code, output = db_check(role, password)
            self.assertEqual(code, 1, output)
            self.assertIn(f"落后 system_tenant_seq：下一个值 167 不大于已用编号 {used}", output)

            # 3. 行级安全：账号看不到租户编号 ≥ 167 的角色。序列已校准（下一个值 used + 1）时看到的已用编号偏小，不报落后，
            #    但也不能算正常：未判断，以 2 退出
            pg(f"ALTER TABLE system_role ENABLE ROW LEVEL SECURITY; "
               f"CREATE POLICY e2e_seq_rls ON system_role FOR SELECT TO {role} USING (tenant_id < 167);")
            pg(f"SELECT setval('{TENANT_SEQ}', {used});")
            code, output = db_check(role, password)
            evidence("db-check row-security", code=code, output=output.strip().replace("\n", " | "))
            self.assertEqual(code, 2, output)
            self.assertIn(f"未判断 system_tenant_seq：下一个值 {used + 1}，可见的已用编号 ", output)
            self.assertIn("表 system_role 对当前账号启用了行级安全", output)
            self.assertNotIn("system_tenant_seq：下一个值 " + str(used + 1) + "，已用编号 " + str(used) + "，正常", output)

            # 4. 校准脚本在行级安全下报错退出（row_security = off），序列不动；原先会按可见的行校准、正常结束
            pg(f"SELECT setval('{TENANT_SEQ}', 167, false);")
            ok, output = run_script(role, password)
            evidence("script row-security", ok=ok, output=output.strip().replace("\n", " | ")[-400:])
            self.assertFalse(ok, output)
            self.assertIn("row-level security", output)
            self.assertEqual(sequence_state(TENANT_SEQ), ("167", "0"))
            # 5. 不受策略限制的账号（本轮账号）照常校准到整库的已用编号
            ok, output = run_script()
            self.assertTrue(ok, output)
            self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        finally:
            pg(f"DROP POLICY IF EXISTS e2e_seq_rls ON system_role; ALTER TABLE system_role DISABLE ROW LEVEL SECURITY; "
               f"DROP OWNED BY {role}; DROP ROLE {role};")
            for sequence, (value, called) in ((TENANT_SEQ, tenant_state), (TOKEN_SEQ, token_state)):
                pg(f"SELECT setval('{sequence}', {value}, {'true' if called == '1' else 'false'});")

    def test_tenant_sequence_after_import(self):
        roles_before = seeded_roles()
        self.assertEqual(len(roles_before), 6, roles_before)
        self.assertEqual(sorted({row[3] for row in roles_before}), ["tenant_admin"])
        if not is_postgres():
            code, output = db_check()
            self.assertEqual(code, 0, output)
            self.assertIn("主业务库不是 PostgreSQL，没有要检查的序列", output)
            body, name, _ = self.create_tenant("a")
            tenant = self.assert_created(body, name, roles_before)
            evidence("tenant-seq mysql", first_tenant=tenant)
            return

        self.assertEqual(count("SELECT COUNT(*) FROM system_tenant WHERE id BETWEEN 167 AND 172;"), 0)
        used = used_tenant_id()
        self.assertGreaterEqual(used, 172)
        # 1. 原样导入的状态：序列下一个值 167，诊断报落后
        initial = sequence_state(TENANT_SEQ)
        if RAW_IMPORT:
            # 三个 FPM、网关与调度进程已经启动并接受过请求，序列仍是根 SQL 的原样：启动不改库；调度进程启动时记了警告
            self.assertEqual(initial, ("167", "0"))
            code, logs = docker_result("logs", SCHEDULER)
            self.assertEqual(code, 0)
            self.assertIn(f"[db] system_tenant_seq：下一个值 167 不大于已用编号 {used}", logs)
            self.assertIn(SCRIPT_HINT, logs)
            self.assertIn("控制频道已订阅", logs)
            evidence("tenant-seq raw-import", state=initial, used=used)
        else:
            # run.sh 导入后、服务启动前已执行校准脚本：下一个值越过种子的 172；这里摆回原样
            self.assertGreater(next_value(initial), 172, initial)
            code, output = db_check()
            if next_value(initial) > used:
                self.assertEqual(code, 0, output)
                self.assertNotIn("落后", output)
            else:
                # 同一轮先跑的模块在带 tenant_id 的表里留下过更大的编号（如 test_auth_login 以不存在的租户 987654321
                # 请求留下的记录），导入时的校准已不够：诊断如实报落后
                holders = [table for table in tenant_tables() if int(pg(
                    f'SELECT COALESCE(MAX(tenant_id), 0) FROM "{table}";')[0][0]) == used]
                evidence("tenant-seq lagging-before-reset", state=initial, used=used, tables=",".join(holders))
                self.assertEqual(code, 1, output)
                self.assertIn(f"落后 system_tenant_seq：下一个值 {next_value(initial)} 不大于已用编号 {used}", output)
            pg(f"SELECT setval('{TENANT_SEQ}', 167, false);")
            evidence("tenant-seq reset", before=initial)
        self.assert_lagging(used)
        # 令牌序列落后同样报出（访问令牌与刷新令牌共用它），摆回后不再报
        token_state, token_used = sequence_state(TOKEN_SEQ), used_token_id()
        if token_used > 1:
            pg(f"SELECT setval('{TOKEN_SEQ}', 1);")
            try:
                code, output = db_check()
                self.assertEqual(code, 1, output)
                self.assertIn(f"落后 system_oauth2_access_token_seq：下一个值 2 不大于已用编号 {token_used}", output)
            finally:
                pg(f"SELECT setval('{TOKEN_SEQ}', {token_state[0]}, {'true' if token_state[1] == '1' else 'false'});")
        self.assert_lagging(used)

        failed, name, username = self.create_tenant("raw")
        self.assertEqual(failed, DUPLICATE_ROLE)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant WHERE name = {sql_string(name)};"), 0)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_users WHERE username = {sql_string(username)};"), 0)
        self.assertEqual(sequence_state(TENANT_SEQ), ("167", "1"))
        evidence("tenant-seq raw-create", response=failed)

        # 2. 执行校准脚本：序列推到已用的最大租户编号（含种子角色的 172），诊断通过
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(used), "1"))
        code, check = db_check()
        self.assertEqual(code, 0, check)
        self.assertNotIn("落后", check)
        self.assertIn(f"system_tenant_seq：下一个值 {used + 1}，已用编号 {used}，正常", check)
        evidence("tenant-seq script", used=used, output=output.strip().replace("\n", " | "), check=check.strip())

        # 3. 第一次创建即成功，编号为已用的最大编号 + 1（原样导入时为 173）
        body, name, _ = self.create_tenant("a")
        tenant = self.assert_created(body, name, roles_before)
        self.assertEqual(tenant, used + 1)
        if RAW_IMPORT:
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
        ahead = tenant + 50
        pg(f"SELECT setval('{TENANT_SEQ}', {ahead});")
        ok, output = run_script()
        self.assertTrue(ok, output)
        self.assertEqual(sequence_state(TENANT_SEQ), (str(ahead), "1"))
        body, name, _ = self.create_tenant("b")
        self.assertEqual(self.assert_created(body, name, roles_before), ahead + 1)
        evidence("tenant-seq ahead", tenant_seq=ahead, next_tenant=ahead + 1)


if __name__ == "__main__":
    unittest.main()
