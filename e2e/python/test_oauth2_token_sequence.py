"""OAuth2 令牌主键：库里已有其它版本写入的令牌行时，登录签发与刷新照常成功、旧行保留、主键不冲突。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- OAuth2RefreshTokenDO 与 OAuth2AccessTokenDO 都是 `@KeySequence("system_oauth2_access_token_seq")`：PostgreSQL 上
  两张表共用访问令牌序列，system_oauth2_refresh_token_seq 不被使用；登录时同一事务先插入刷新令牌、再插入访问令牌
- MySQL 上两张表各自自增

PostgreSQL 的三种库状态（序列先推过已用的最大编号，只前移、不回退，合成行用完删除）：
- Java 写入：两张表的行都取访问令牌序列，刷新令牌序列停在原处（修订前的 Python 取它，与已有的刷新令牌主键冲突）
- Family 修订前写入：刷新令牌取自刷新令牌序列、可能超过访问令牌序列；需先执行 python/AGENTS.md 第 13 节的序列初始化，
  未执行时签发与已有主键冲突、整笔回滚
- 同一事务内访问令牌主键冲突：已插入的刷新令牌随之回滚
"""

import secrets
import sys
import unittest

from e2e_support import is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import PERMISSION_INFO, bearer, login, tenant_headers
from test_system_admin import SYSTEM_ERROR

ACCESS_SEQ = "system_oauth2_access_token_seq"
REFRESH_SEQ = "system_oauth2_refresh_token_seq"

# python/AGENTS.md 第 13 节「OAuth2 令牌序列」的初始化语句（原样）。三参数 setval：没有编号达到 last_value 时保留
# is_called（未取过号的空库下一个仍是 last_value，不跳号），否则推到已用的最大编号并标记已取
SEQUENCE_INIT = (f"SELECT setval('{ACCESS_SEQ}', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) "
                 f"FROM {ACCESS_SEQ} s, (SELECT GREATEST("
                 "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), "
                 "(SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) AS id) m;")
# 同节回切到按表名取刷新序列的旧版本前的对齐语句（原样）
ROLLBACK_INIT = (f"SELECT setval('{REFRESH_SEQ}', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) "
                 f"FROM {REFRESH_SEQ} s, (SELECT COALESCE(MAX(id), 0) AS id FROM system_oauth2_refresh_token) m;")


def evidence(name, **values):
    print(f"[evidence] {name} " + " ".join(f"{key}={value}" for key, value in values.items()), file=sys.stderr)


def new_token():
    return "e2eseq" + secrets.token_hex(13)  # 32 个字符：refresh_token 列宽


def refresh(refresh_token):
    return request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh_token, headers=tenant_headers())


def scalar(sql):
    return int(pg(sql)[-1][0])


def pg(sql):
    return run_sql(sql, rewrite=False)


class TokenSequenceTest(unittest.TestCase):
    maxDiff = None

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
        """本用例写入的合成行（编号、表、令牌）。"""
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
        """登录或刷新返回的令牌在库里的编号：(刷新令牌编号, 访问令牌编号)。"""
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
        evidence("java", base=x, legacy=[row[0] for row in before], login=(x + 5, x + 6), refresh=x + 7, java_refresh=x + 8)

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_after_family_rows_requires_sequence_init(self):
        # 修订前的 Family：刷新令牌取自刷新令牌序列（领先访问令牌序列 2），访问令牌取自访问令牌序列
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

        pg(SEQUENCE_INIT)
        self.assertEqual(scalar(f"SELECT last_value FROM {ACCESS_SEQ};"), x + 4)
        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 5, x + 6))
        refreshed = refresh(logged_in["data"]["refreshToken"])
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(self.issued_ids(refreshed), (x + 5, x + 7))
        self.assertEqual([row for row in self.legacy_rows() if row in before], before)
        evidence("family", base=x, legacy=[row[0] for row in before], failed_login="23505@x+3", init_to=x + 4,
                 login=(x + 5, x + 6), refresh=x + 7)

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
    def test_rollback_realigns_refresh_sequence(self):
        # 修订版签发后回切到按表名取刷新序列的旧版本：旧序列落后于修订版写入的刷新令牌主键，先按
        # python/AGENTS.md 第 13 节的回切语句对齐，旧版本取号才不冲突
        x = self.push_sequences(0)
        logged_in = login()
        self.assertEqual(logged_in["code"], 0, logged_in)
        self.tokens.append(logged_in["data"]["refreshToken"])
        self.assertEqual(self.issued_ids(logged_in), (x + 1, x + 2))
        # 未对齐：旧版本的下一个刷新令牌编号 x + 1 已被修订版占用
        self.assertEqual(scalar(f"SELECT last_value FROM {REFRESH_SEQ};"), x)
        pg(ROLLBACK_INIT)
        self.assertEqual(scalar(f"SELECT last_value FROM {REFRESH_SEQ};"), x + 1)
        pg(ROLLBACK_INIT)  # 静止数据上重复执行结果相同
        self.assertEqual(scalar(f"SELECT last_value FROM {REFRESH_SEQ};"), x + 1)
        token, sql = self.refresh_row_sql(f"nextval('{REFRESH_SEQ}')")  # 旧版本的取号
        pg(sql)
        self.assertEqual(run_sql(f"SELECT id FROM system_oauth2_refresh_token WHERE refresh_token = {sql_string(token)};"),
                         [[str(x + 2)]])
        evidence("rollback_realign", base=x, login=(x + 1, x + 2), realigned_to=x + 1, old_version_refresh=x + 2)

    @unittest.skipUnless(is_postgres(), "PostgreSQL 的序列")
    def test_sequence_statements_keep_unused_sequence(self):
        """两条语句换到本用例新建的序列与表上原样执行（只替换对象名）：未取过号的空序列、表里没有行时下一个仍取 1，
        重复执行不变；表里已有 1 时下一个取 2；已取到 5、表里最大 3 时不动（下一个 6）；表里最大 9 时推到 9（下一个
        10）。修订前的两参数 setval 在空库上把序列标记为已取，第一个编号从 2 开始。"""
        suffix = secrets.token_hex(4)
        seq, refresh_table, access_table = f"e2e_seq_{suffix}", f"e2e_refresh_{suffix}", f"e2e_access_{suffix}"
        self.addCleanup(pg, f"DROP SEQUENCE IF EXISTS {seq}; DROP TABLE IF EXISTS {refresh_table}, {access_table};")
        init = (SEQUENCE_INIT.replace(ACCESS_SEQ, seq).replace("system_oauth2_refresh_token", refresh_table)
                .replace("system_oauth2_access_token", access_table))
        realign = ROLLBACK_INIT.replace(REFRESH_SEQ, seq).replace("system_oauth2_refresh_token", refresh_table)
        self.assertNotIn("system_oauth2", init + realign)

        def fresh(*ids):
            pg(f"DROP SEQUENCE IF EXISTS {seq}; DROP TABLE IF EXISTS {refresh_table}, {access_table}; "
               f"CREATE SEQUENCE {seq} START 1; CREATE TABLE {refresh_table} (id int8 PRIMARY KEY); "
               f"CREATE TABLE {access_table} (id int8 PRIMARY KEY);"
               + "".join(f" INSERT INTO {refresh_table} VALUES ({i});" for i in ids))

        def next_after(*statements):
            for statement in statements:
                pg(statement)
            return scalar(f"SELECT nextval('{seq}');")

        results = {}
        for name, statement in (("init", init), ("realign", realign)):
            fresh()
            results[(name, "empty")] = next_after(statement, statement)
            fresh(1)
            results[(name, "row_1")] = next_after(statement)
            fresh(3)
            results[(name, "called_5_max_3")] = next_after(f"SELECT setval('{seq}', 5);", statement, statement)
            fresh(9)
            results[(name, "called_5_max_9")] = next_after(f"SELECT setval('{seq}', 5);", statement, statement)
        for name in ("init", "realign"):
            self.assertEqual([results[(name, case)] for case in ("empty", "row_1", "called_5_max_3", "called_5_max_9")],
                             [1, 2, 6, 10], name)
        # 对照：修订前的两参数写法在同一空库上跳过 1
        fresh()
        results[("two_arg", "empty")] = next_after(f"SELECT setval('{seq}', GREATEST((SELECT last_value FROM {seq}), "
                                                   f"(SELECT COALESCE(MAX(id), 0) FROM {refresh_table})));")
        self.assertEqual(results[("two_arg", "empty")], 2)
        evidence("sequence_is_called", **{f"{name}_{case}": value for (name, case), value in results.items()})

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
