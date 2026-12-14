"""OAuth2 令牌主键：库里已有其它版本写入的令牌行时，登录签发与刷新照常成功、旧行保留、主键不冲突。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- OAuth2RefreshTokenDO 与 OAuth2AccessTokenDO 都是 `@KeySequence("system_oauth2_access_token_seq")`：PostgreSQL 上
  两张表共用访问令牌序列，system_oauth2_refresh_token_seq 不被使用；登录时同一事务先插入刷新令牌、再插入访问令牌
- MySQL 上两张表各自自增

PostgreSQL 的三种库状态（序列先推过已用的最大编号，只前移、不回退，合成行用完删除）：
- Java 写入：两张表的行都取访问令牌序列，刷新令牌序列停在原处（修订前的 .NET 取它，与已有的刷新令牌主键冲突）；
  执行 dotnet/scripts/postgresql-after-import.sql 不改动访问令牌序列；这是已有业务数据（无并发写入）上执行脚本的证据，
  两种库状态下租户序列只前移、下一次取号大于已用的租户编号，复跑不变（全新导入后的执行与复跑由 dotnet/scripts/testdb.sh 核对）
- .NET 修订前写入：刷新令牌取自刷新令牌序列、可能超过访问令牌序列；需先执行 dotnet/AGENTS.md 第 13 节的初始化
  （同一脚本的第二段），未执行时签发与已有主键冲突、整笔回滚；脚本可重复执行
- 同一事务内访问令牌主键冲突：已插入的刷新令牌随之回滚
与 e2e/go/test_oauth2_token_sequence.py 的场景相同，初始化改为执行 .NET 部署方实际执行的脚本文件。
"""

import pathlib
import secrets
import sys
import unittest

from e2e_support import is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import PERMISSION_INFO, bearer, login, tenant_headers
from test_system_admin import SYSTEM_ERROR

ACCESS_SEQ = "system_oauth2_access_token_seq"
REFRESH_SEQ = "system_oauth2_refresh_token_seq"

# dotnet/AGENTS.md 第 13 节：部署方导入后（以及升级到本修订时）显式执行的脚本，原样执行
AFTER_IMPORT_SQL = (pathlib.Path(__file__).resolve().parents[2] / "dotnet" / "scripts" / "postgresql-after-import.sql").read_text(
    encoding="utf-8")
# 同节：回切到修订前的版本（刷新令牌取 system_oauth2_refresh_token_seq）之前执行的脚本，原样执行
BEFORE_ROLLBACK_SQL = (pathlib.Path(__file__).resolve().parents[2] / "dotnet" / "scripts" / "postgresql-before-rollback.sql").read_text(
    encoding="utf-8")


def evidence(name, **values):
    print(f"[evidence] {name} " + " ".join(f"{key}={value}" for key, value in values.items()), file=sys.stderr)


def new_token():
    return "e2eseq" + secrets.token_hex(13)  # 32 个字符：refresh_token 列宽


def refresh(refresh_token):
    return request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh_token, headers=tenant_headers())


def pg(sql):
    return run_sql(sql, rewrite=False)


def scalar(sql):
    return int(pg(sql)[-1][0])


def access_seq_state():
    return tuple(pg(f"SELECT last_value, is_called FROM {ACCESS_SEQ};")[-1])


def tenant_seq_state():
    return tuple(pg("SELECT last_value, is_called FROM system_tenant_seq;")[-1])


def tenant_seq_next():
    """租户序列的下一次取号（is_called 为 t 时 last_value + 1）。"""
    return scalar("SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM system_tenant_seq;")


class TokenSequenceTest(unittest.TestCase):
    maxDiff = None

    def assert_tenant_seq_after_script(self, before_next):
        """已有业务数据上执行脚本后：租户序列只前移，下一次取号大于租户与角色所属租户已用的最大编号（其它用例留下的大编号
        tenant_id 也会把它推上去）。"""
        after_next = tenant_seq_next()
        self.assertGreaterEqual(after_next, before_next)
        used = scalar("SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_tenant), "
                      "(SELECT COALESCE(MAX(tenant_id), 0) FROM system_role));")
        self.assertGreater(after_next, used)
        return after_next

    def setUp(self):
        self.root = root_admin()
        self.tokens = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        if self.tokens:
            values = ", ".join(sql_string(token) for token in self.tokens)
            run_sql(f"DELETE FROM system_oauth2_access_token WHERE refresh_token IN ({values}); "
                    f"DELETE FROM system_oauth2_refresh_token WHERE refresh_token IN ({values});")

    def refresh_row_sql(self, id_sql):
        token = new_token()
        self.tokens.append(token)
        return token, (f"INSERT INTO system_oauth2_refresh_token (id, user_id, refresh_token, user_type, client_id, "
                       f"expires_time, tenant_id) VALUES ({id_sql}, {self.root['user_id']}, '{token}', 2, 'default', "
                       f"LOCALTIMESTAMP + INTERVAL '1 day', {self.root['tenant_id']});")

    def access_row_sql(self, id_sql, refresh_token):
        return (f"INSERT INTO system_oauth2_access_token (id, user_id, user_type, user_info, access_token, refresh_token, "
                f"client_id, expires_time, tenant_id) VALUES ({id_sql}, {self.root['user_id']}, 2, '{{}}', '{new_token()}', "
                f"'{refresh_token}', 'default', LOCALTIMESTAMP + INTERVAL '30 minutes', {self.root['tenant_id']});")

    def legacy_rows(self):
        """本用例写入的令牌行（编号、表、刷新令牌）。"""
        values = ", ".join(sql_string(token) for token in self.tokens)
        return run_sql(f"SELECT id, 'refresh', refresh_token FROM system_oauth2_refresh_token WHERE refresh_token IN ({values}) "
                       f"UNION ALL SELECT id, 'access', refresh_token FROM system_oauth2_access_token "
                       f"WHERE refresh_token IN ({values}) ORDER BY 1;")

    def push_sequences(self, access_at, refresh_at=None):
        """两个序列推过两张表已用的最大编号再加 100（只前移），返回该基准值 x；access_at、refresh_at 为相对 x 的偏移。"""
        x = scalar(f"SELECT GREATEST((SELECT last_value FROM {ACCESS_SEQ}), (SELECT last_value FROM {REFRESH_SEQ}), "
                   "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), "
                   "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) + 100;")
        pg(f"SELECT setval('{ACCESS_SEQ}', {x + access_at}); "
           f"SELECT setval('{REFRESH_SEQ}', {x + (access_at if refresh_at is None else refresh_at)});")
        return x

    def issued_ids(self, result):
        """登录或刷新返回的令牌在库里的编号：(刷新令牌编号, 访问令牌编号)；访问令牌可用于鉴权。"""
        data = result["data"]
        refresh_id = run_sql("SELECT id FROM system_oauth2_refresh_token WHERE refresh_token = "
                             f"{sql_string(data['refreshToken'])};")
        access_id = run_sql(f"SELECT id, refresh_token FROM system_oauth2_access_token WHERE access_token = "
                            f"{sql_string(data['accessToken'])};")
        self.assertEqual(len(refresh_id), 1)
        self.assertEqual(access_id[0][1], data["refreshToken"])
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(data["accessToken"]))["code"], 0)
        return int(refresh_id[0][0]), int(access_id[0][0])

    def token_count(self):
        return run_sql("SELECT (SELECT COUNT(*) FROM system_oauth2_refresh_token), "
                       "(SELECT COUNT(*) FROM system_oauth2_access_token);")[0]

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_after_java_rows(self):
        x = self.push_sequences(0)
        java = []
        for _ in range(2):
            token, sql = self.refresh_row_sql(f"nextval('{ACCESS_SEQ}')")
            pg(sql + self.access_row_sql(f"nextval('{ACCESS_SEQ}')", token))
            java.append(token)
        before = self.legacy_rows()
        self.assertEqual([int(row[0]) for row in before], [x + 1, x + 2, x + 3, x + 4])
        # 刷新令牌序列的下一个值 x + 1 正是 Java 写入的刷新令牌主键
        self.assertEqual(scalar(f"SELECT last_value FROM {REFRESH_SEQ};"), x)
        # 只由 Java 写过的库：初始化脚本不改动访问令牌序列；已有业务数据、无并发写入时租户序列只前移
        tenant_before = tenant_seq_next()
        pg(AFTER_IMPORT_SQL)
        self.assertEqual(access_seq_state(), (str(x + 4), "1"))
        tenant_after = self.assert_tenant_seq_after_script(tenant_before)

        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 5, x + 6))
        refreshed = refresh(logged_in["data"]["refreshToken"])
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(self.issued_ids(refreshed), (x + 5, x + 7))
        # Java 写入的刷新令牌照常刷新
        from_java = refresh(java[0])
        self.assertEqual(from_java["code"], 0, from_java)
        self.assertEqual(self.issued_ids(from_java), (x + 1, x + 8))
        self.assertEqual(scalar(f"SELECT last_value FROM {REFRESH_SEQ};"), x)
        self.assertEqual([row for row in self.legacy_rows() if row in before], before)
        evidence("java", base=x, legacy=[row[0] for row in before], login=(x + 5, x + 6), refresh=x + 7, java_refresh=x + 8,
                 tenant_next=f"{tenant_before}->{tenant_after}")

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_after_family_rows_requires_sequence_init(self):
        # 修订前的 .NET：刷新令牌取自刷新令牌序列（领先访问令牌序列 2），访问令牌取自访问令牌序列
        x = self.push_sequences(0, refresh_at=2)
        for _ in range(2):
            token, sql = self.refresh_row_sql(f"nextval('{REFRESH_SEQ}')")
            pg(sql + self.access_row_sql(f"nextval('{ACCESS_SEQ}')", token))
        before = self.legacy_rows()
        self.assertEqual([(int(row[0]), row[1]) for row in before],
                         [(x + 1, "access"), (x + 2, "access"), (x + 3, "refresh"), (x + 4, "refresh")])
        counts = self.token_count()

        # 未初始化序列：刷新令牌取到 x + 3，与已有主键冲突，整笔回滚
        self.assertEqual(login(), SYSTEM_ERROR)
        self.assertEqual(self.token_count(), counts)
        self.assertEqual(self.legacy_rows(), before)

        tenant_before = tenant_seq_next()
        pg(AFTER_IMPORT_SQL)
        self.assertEqual(access_seq_state(), (str(x + 4), "1"))
        tenant_after = self.assert_tenant_seq_after_script(tenant_before)
        tenant_state = tenant_seq_state()
        pg(AFTER_IMPORT_SQL)  # 可重复执行：两条序列都不再改动
        self.assertEqual(access_seq_state(), (str(x + 4), "1"))
        self.assertEqual(tenant_seq_state(), tenant_state)
        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 5, x + 6))
        refreshed = refresh(logged_in["data"]["refreshToken"])
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(self.issued_ids(refreshed), (x + 5, x + 7))
        # 修订前写入的刷新令牌照常刷新
        legacy_refresh = next(row for row in before if row[1] == "refresh")
        from_legacy = refresh(legacy_refresh[2])
        self.assertEqual(from_legacy["code"], 0, from_legacy)
        self.assertEqual(self.issued_ids(from_legacy), (int(legacy_refresh[0]), x + 8))
        self.assertEqual([row for row in self.legacy_rows() if row in before], before)
        evidence("family", base=x, legacy=[row[0] for row in before], failed_login="23505@x+3", init_to=x + 4,
                 login=(x + 5, x + 6), refresh=x + 7, legacy_refresh=x + 8, tenant_next=f"{tenant_before}->{tenant_after}")

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_access_conflict_rolls_back_refresh(self):
        x = self.push_sequences(0)
        token = new_token()
        self.tokens.append(token)
        # 只有访问令牌的旧行占着 x + 2：签发时刷新令牌取 x + 1 成功、访问令牌取 x + 2 冲突
        pg(self.access_row_sql(x + 2, token))
        counts = self.token_count()
        self.assertEqual(login(), SYSTEM_ERROR)
        self.assertEqual(self.token_count(), counts)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE id = {x + 1};"), [["0"]])
        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 3, x + 4))
        evidence("rollback", base=x, conflict_access=x + 2, rolled_back_refresh=x + 1, login=(x + 3, x + 4))

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_before_rollback_syncs_legacy_refresh_seq(self):
        # 本版本签发后，不再使用的刷新令牌序列停在 x，下一次取号 x + 1 正是本版本写入的刷新令牌主键（回切后的旧版本会冲突）
        x = self.push_sequences(0)
        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 1, x + 2))
        self.assertEqual(tuple(pg(f"SELECT last_value, is_called FROM {REFRESH_SEQ};")[-1]), (str(x), "1"))

        output = pg(BEFORE_ROLLBACK_SQL)
        self.assertEqual(output[-1], [str(x + 1), "1", str(x + 1)])
        self.assertEqual(pg(BEFORE_ROLLBACK_SQL)[-1], output[-1])  # 可重复执行，不再改动
        self.assertEqual(access_seq_state(), (str(x + 2), "1"))
        # 旧版本的签发：刷新令牌取刷新令牌序列，取到 x + 2，不与已有刷新令牌冲突
        token, sql = self.refresh_row_sql(f"nextval('{REFRESH_SEQ}')")
        pg(sql)
        self.assertEqual(run_sql(f"SELECT id FROM system_oauth2_refresh_token WHERE refresh_token = {sql_string(token)};"),
                         [[str(x + 2)]])
        evidence("before_rollback", base=x, login=(x + 1, x + 2), refresh_seq=f"{x}->{x + 1}", legacy_refresh=x + 2)

    @unittest.skipIf(is_postgres(), "MySQL 自增")
    def test_mysql_after_existing_rows(self):
        java = []
        for _ in range(2):
            token = new_token()
            self.tokens.append(token)
            run_sql(f"INSERT INTO system_oauth2_refresh_token (user_id, refresh_token, user_type, client_id, expires_time, "
                    f"tenant_id) VALUES ({self.root['user_id']}, '{token}', 2, 'default', NOW() + INTERVAL 1 DAY, "
                    f"{self.root['tenant_id']}); "
                    f"INSERT INTO system_oauth2_access_token (user_id, user_type, user_info, access_token, refresh_token, "
                    f"client_id, expires_time, tenant_id) VALUES ({self.root['user_id']}, 2, '{{}}', '{new_token()}', "
                    f"'{token}', 'default', NOW() + INTERVAL 30 MINUTE, {self.root['tenant_id']});")
            java.append(token)
        before = self.legacy_rows()
        old_refresh = max(int(row[0]) for row in before if row[1] == "refresh")
        old_access = max(int(row[0]) for row in before if row[1] == "access")

        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        refresh_id, access_id = self.issued_ids(logged_in)
        self.assertGreater(refresh_id, old_refresh)
        self.assertGreater(access_id, old_access)
        refreshed = refresh(logged_in["data"]["refreshToken"])
        self.assertEqual(refreshed["code"], 0, refreshed)
        refreshed_ids = self.issued_ids(refreshed)
        self.assertEqual(refreshed_ids[0], refresh_id)
        self.assertGreater(refreshed_ids[1], access_id)
        from_java = refresh(java[0])
        self.assertEqual(from_java["code"], 0, from_java)
        self.assertEqual(self.issued_ids(from_java)[0], int(next(row[0] for row in before
                                                                 if row[1] == "refresh" and row[2] == java[0])))
        self.assertEqual([row for row in self.legacy_rows() if row in before], before)
        evidence("mysql", legacy=[row[0] for row in before], login=(refresh_id, access_id), refresh=refreshed_ids[1])


if __name__ == "__main__":
    unittest.main()
