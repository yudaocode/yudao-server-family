"""数据库方言差异（同 Go 参照 db 包）：连接串、bit(1)/bool、deleted int2、FIND_IN_SET。"""

import asyncio
import contextlib
import hashlib
import math
from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import BigInteger, Column, MetaData, String, Table, insert, select
from sqlalchemy.dialects import mysql, oracle, postgresql
from sqlalchemy.dialects.mssql.base import MSExecutionContext
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.interfaces import ExecuteStyle
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.framework.common.util.number import round_float32
from app.framework.db import (
    MYSQL,
    MYSQL_LOCK_NAME_SQL,
    ORACLE,
    POSTGRESQL,
    SQLSERVER,
    Bit,
    Database,
    DatabaseUrlError,
    Deleted,
    JavaDouble,
    JavaFloat,
    NumericId,
    find_in_set,
    insert_returning_id,
    not_deleted,
    parse_database_url,
    parse_mysql_url,
)
from app.framework.db.database import NamedLockBusyError, _advisory_lock_key, _lock_row, _try_transaction_lock
from app.framework.db.dialects import YudaoSqlServerDialect
from app.framework.db.query import GeneratedKeyOverflowError
from app.system.oauth2 import token_repository
from app.system.sms.code import SEND_ADVISORY_LOCK_NAME, SEND_LOCK_NAMESPACE, SEND_LOCK_ROW
from app.system.social import repository as social_repository
from app.system.tenant import repository as tenant_repository
from app.system.user import repository as user_repository

MY = mysql.dialect()
PG = postgresql.dialect()
ORA = oracle.dialect()
MS = YudaoSqlServerDialect()

table = Table(
    "t_demo",
    MetaData(),
    Column("id", BigInteger, primary_key=True),
    Column("websites", String),
    Column("deleted", Deleted()),
)


def test_parse_mysql_url_ignores_query() -> None:
    parsed = parse_database_url("mysql://u%40x:p%3Aw@db.local/ruoyi?ignored=1")
    assert parsed.kind == MYSQL
    assert parsed.params == {"host": "db.local", "port": 3306, "user": "u@x", "password": "p:w", "database": "ruoyi"}
    assert parse_mysql_url("mysql://u:p@h:3307/d")["port"] == 3307


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_parse_postgres_url(scheme: str) -> None:
    parsed = parse_database_url(f"{scheme}://u:p@h/d?sslmode=require&application_name=yudao")
    assert parsed.kind == POSTGRESQL
    assert parsed.params == {
        "host": "h",
        "port": 5432,
        "user": "u",
        "password": "p",
        "database": "d",
        "ssl": "require",
        "server_settings": {"application_name": "yudao"},
    }


@pytest.mark.parametrize(
    ("url", "port"),
    [
        ("postgres://u:p@h/d", 5432),
        ("postgres://u:p@h:/d", 5432),
        ("postgresql://u:p@h:1/d", 1),
        ("postgres://u:p@h:5433/d", 5433),
        ("postgres://u:p@h:65535/d", 65535),
        ("postgres://u:p@[::1]:6543/d", 6543),
        ("mysql://u:p@h/d", 3306),
        ("mysql://u:p@h:/d", 3306),
        ("mysql://u:p@h:3307/d", 3307),
        # MySQL 保留既有行为：显式 0 取 3306
        ("mysql://u:p@h:0/d", 3306),
    ],
)
def test_parse_url_port(url: str, port: int) -> None:
    assert parse_database_url(url).params["port"] == port


def test_parse_oracle_url() -> None:
    parsed = parse_database_url("oracle://root:p%40w@db.local/FREEPDB1")
    assert parsed.kind == ORACLE
    assert parsed.params == {
        "host": "db.local",
        "port": 1521,
        "user": "root",
        "password": "p@w",
        "service_name": "FREEPDB1",
    }
    assert parse_database_url("oracle://u:p@h:1522/XEPDB1").params["port"] == 1522


def test_parse_sql_server_url() -> None:
    parsed = parse_database_url("sqlserver://sa:p%3Bw@db.local/ruoyi?encrypt=true&trustServerCertificate=true")
    assert parsed.kind == SQLSERVER
    assert parsed.params == {
        "host": "db.local",
        "port": 1433,
        "user": "sa",
        "password": "p;w",
        "database": "ruoyi",
        "query": {"Encrypt": "yes", "TrustServerCertificate": "yes"},
    }
    # 不写加密参数时不下发，由驱动按默认值加密并校验证书
    assert parse_database_url("sqlserver://sa:p@h:1434/d").params["query"] == {}


@pytest.mark.parametrize(
    "url",
    [
        "sqlserver://u:secret@h:0/d",
        "sqlserver://u:secret@h/d?encrypt=maybe",
        "sqlserver://u:secret@h/d?Server=other",
        "oracle://u:secret@h:0/d",
        "oracle://u:secret@h/d?mode=sysdba",
        "oracle://u:secret@h/",
        "postgres://u:secret@h:0/d",
        "postgresql://u:secret@h:00/d",
        "postgres://u:secret@h/d?sslmode=bogus",
        "postgres://u:secret@h/d?search_path=x",
        "postgres://u:secret@h/d?broken",
        "postgres://u:secret@h/",
        "sqlite://u:secret@h/d",
        "postgres://u:secret@h:99999/d",
    ],
)
def test_parse_invalid_url_hides_password(url: str) -> None:
    with pytest.raises(DatabaseUrlError) as raised:
        parse_database_url(url)
    assert "secret" not in str(raised.value)


def test_parse_mysql_url_rejects_postgres() -> None:
    with pytest.raises(DatabaseUrlError):
        parse_mysql_url("postgres://u:p@h/d")


@pytest.mark.parametrize(
    ("dialect", "value", "expected"),
    [
        (MY, True, 1),
        (MY, False, 0),
        (ORA, True, 1),
        (ORA, False, 0),
        (MS, True, 1),
        (MS, False, 0),
        (PG, 1, True),
        (PG, 0, False),
        (PG, None, None),
    ],
)
def test_bit_bind(dialect: Dialect, value: Any, expected: Any) -> None:
    assert Bit().process_bind_param(value, dialect) == expected


def test_bit_and_deleted_column_types() -> None:
    assert Bit().load_dialect_impl(PG).compile(dialect=PG) == "BOOLEAN"
    assert Bit().load_dialect_impl(MY).compile(dialect=MY) == "BIT(1)"
    assert Deleted().load_dialect_impl(PG).compile(dialect=PG) == "SMALLINT"
    assert Deleted().load_dialect_impl(MY).compile(dialect=MY) == "BIT(1)"
    # SQLAlchemy 的 Oracle 方言把 SMALLINT 写成 INTEGER，两者在 Oracle 都是 number
    assert Bit().load_dialect_impl(ORA).compile(dialect=ORA) == "INTEGER"
    assert Deleted().load_dialect_impl(ORA).compile(dialect=ORA) == "INTEGER"
    assert Bit().load_dialect_impl(MS).compile(dialect=MS) == "SMALLINT"
    assert Deleted().load_dialect_impl(MS).compile(dialect=MS) == "SMALLINT"
    # deleted 在两种库上都按 0/1 写入与比较
    assert Deleted().process_bind_param(True, PG) == 1
    assert Deleted().process_bind_param(False, MY) == 0
    assert Bit().process_result_value(b"\x01", MY) is True
    assert Bit().process_result_value(0, PG) is False


def test_numeric_id_reads_int() -> None:
    # system_social_user 等表的主键在 PostgreSQL 是 numeric(20,0)，asyncpg 读出 Decimal
    assert NumericId().process_result_value(Decimal("12"), PG) == 12
    assert type(NumericId().process_result_value(Decimal("12"), PG)) is int
    assert NumericId().process_result_value(None, PG) is None
    assert NumericId().process_result_value(7, MY) == 7


def test_named_lock_names() -> None:
    # MySQL 锁名在服务端拼上库名再取 SHA-1，与 PHP、Node.js 的短信签发锁同一写法；最长 'yudao:' + 17 + ':' + 40 = 64
    assert MYSQL_LOCK_NAME_SQL == (
        "CONCAT('yudao:', :namespace, ':', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', :key)))"
    )
    # PostgreSQL 咨询锁键：同名稳定、落在 bigint 范围内
    key = _advisory_lock_key("sms_code_send_lock:13900000000")
    assert key == _advisory_lock_key("sms_code_send_lock:13900000000")
    assert key != _advisory_lock_key("sms_code_send_lock:13900000001")
    assert -(2**63) <= key < 2**63


# 两个前代对手机号 13900000000 实际使用的签发锁：用各自提交里的 `_mysql_lock_name`、`_advisory_lock_key` 原函数算出后
# 写成字面量（output/family-six-system-infra.PUzvG2/python/r13/sms/vectors.py），不随当前哈希函数变化
B90CF6D_PG_KEY = 8778982280397403946  # SHA-256("sms_code_send_lock:13900000000") 前 8 字节
B90CF6D_MYSQL_NAME = "sms_code_send_lock:13900000000"  # 不超过 64 个字符时原样作为 GET_LOCK 名称
P115D495_PG_KEY = 9019380467038286230  # SHA-256("sms_code_send:13900000000") 前 8 字节


def test_sms_send_lock_against_previous_versions() -> None:
    """当前签发锁与两个前代的对应关系：PostgreSQL 与 b90cf6d 同键、与 115d495
    不同；MySQL 与 b90cf6d 的原样短名不同，与 115d495 是同一个服务端表达式（MYSQL_LOCK_NAME_SQL 原文见上）。"""
    current_pg = _advisory_lock_key(SEND_ADVISORY_LOCK_NAME.format("13900000000"))
    assert current_pg == B90CF6D_PG_KEY
    assert current_pg != P115D495_PG_KEY
    assert _advisory_lock_key(f"{SEND_LOCK_NAMESPACE}:13900000000") == P115D495_PG_KEY  # 不传 advisory_name 时的默认键
    current_mysql = "yudao:sms_code_send:" + hashlib.sha1(b"ruoyi-vue-pro:13900000000").hexdigest()
    assert current_mysql == "yudao:sms_code_send:c05f9da867f0825ba94ff0a74a7ed68fea9b6915"
    assert current_mysql != B90CF6D_MYSQL_NAME


async def test_named_lock_namespace_length() -> None:
    # 命名空间超过 17 个字符时 MySQL 锁名会超过 64 个字符：进入前就拒绝，不连库
    db = Database(create_async_engine("mysql+asyncmy://u:p@127.0.0.1:1/d"), ZoneInfo("Asia/Shanghai"))
    for namespace in ("", "x" * 18):
        with pytest.raises(ValueError, match="命名空间"):
            async with db.locked_transaction(namespace, "13900000000", row=SEND_LOCK_ROW):
                pass
    await db.dispose()


@pytest.mark.parametrize(
    ("kind", "dialect", "status", "expected"),
    [
        (SQLSERVER, MS, 0, True),
        (SQLSERVER, MS, 1, True),
        (SQLSERVER, MS, -1, False),
        (SQLSERVER, MS, -999, None),
        (ORACLE, ORA, 0, True),
        (ORACLE, ORA, 1, False),
        (ORACLE, ORA, 4, None),
    ],
)
async def test_transaction_lock(kind: str, dialect: Dialect, status: int, expected: bool | None) -> None:
    """sp_getapplock 返回 0、1 为取得，-1 为忙；DBMS_LOCK.REQUEST 返回 0 为取得，1 为忙；其它按失败，不当作锁忙。
    都不等待，随事务释放。"""
    conn = Mock(spec=AsyncConnection)
    conn.execute.return_value = Mock(scalar_one=Mock(return_value=status), out_parameters={"status": status})
    if expected is None:
        with pytest.raises(RuntimeError, match=str(status)):
            await _try_transaction_lock(conn, kind, "job:h")
    else:
        assert await _try_transaction_lock(conn, kind, "job:h") is expected
    statement, params = conn.execute.await_args.args
    assert params == {"key": "job:h"}
    sql = str(statement.compile(dialect=dialect))
    if kind == SQLSERVER:
        assert "@LockOwner = 'Transaction', @LockTimeout = 0" in sql and sql.endswith("SELECT @status")
    else:
        assert sql.startswith("BEGIN :status := DBMS_LOCK.REQUEST(") and sql.endswith("X_MODE, 0, TRUE); END;")


async def test_oceanbase_lock_row() -> None:
    """同名占用同一个负数主键、插入后删除；等锁超时按锁忙，其它数据库错误照常抛出。"""
    conn = Mock(spec=AsyncConnection)
    for name in ("sms_code_send:13900000000", "sms_code_send:13900000000", "sms_code_send:13900000001"):
        await _lock_row(conn, SEND_LOCK_ROW, name)
    calls = [(str(call.args[0]), call.args[1]["id"]) for call in conn.execute.await_args_list]
    assert calls[0][0].startswith("INSERT INTO system_sms_code (id, mobile, ")
    assert calls[1][0] == "DELETE FROM system_sms_code WHERE id = :id"
    ids = [row_id for _, row_id in calls]
    assert ids[0] == ids[1] == ids[2] < 0 and ids[4] == ids[5] != ids[0]
    for code, expected in ((1205, NamedLockBusyError), (1364, OperationalError)):
        conn.execute.side_effect = OperationalError("INSERT", {}, Exception(code, "x"))
        with pytest.raises(expected):
            await _lock_row(conn, SEND_LOCK_ROW, "a")


class _LockServer:
    """只模拟加锁的假 MySQL、OceanBase。exclusive 为假时 GET_LOCK 对谁都返回 1、RELEASE_LOCK 只认最后一个取到的会话
    （OceanBase 首次并发申请同一锁名时会这样）；插入的主键被别的未结束事务占用时等它结束。"""

    def __init__(self, version: str, *, exclusive: bool) -> None:
        self.version, self.exclusive = version, exclusive
        self.owners: dict[str, _LockConnection] = {}
        self.rows: dict[int, asyncio.Lock] = {}
        self.statements: list[str] = []
        self.invalidated = 0

    def database(self) -> Database:
        db = Database(create_async_engine("mysql+asyncmy://u:p@127.0.0.1:1/d"), ZoneInfo("Asia/Shanghai"))
        db.engine = SimpleNamespace(dialect=MY, connect=self.connect)  # type: ignore[assignment]
        db._sessions = lambda bind: contextlib.nullcontext(Mock(info={}))  # type: ignore[assignment]
        return db

    @contextlib.asynccontextmanager
    async def connect(self) -> AsyncIterator["_LockConnection"]:
        yield _LockConnection(self)


class _LockConnection:
    def __init__(self, server: _LockServer) -> None:
        self.server = server
        self.held: list[asyncio.Lock] = []

    async def execution_options(self, **_: Any) -> None: ...

    async def commit(self) -> None: ...

    async def invalidate(self) -> None:
        self.server.invalidated += 1

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        try:
            yield
        finally:
            while self.held:
                self.held.pop().release()

    async def execute(self, statement: Any, params: Any = None) -> Any:
        sql, server, value = str(statement), self.server, None
        server.statements.append(sql)
        if "VERSION()" in sql:
            value = server.version
        elif "RELEASE_LOCK" in sql:
            value = int(server.owners.get(params["key"]) is self)
            if value:
                del server.owners[params["key"]]
        elif "GET_LOCK" in sql:
            value = int(not server.exclusive or params["key"] not in server.owners)
            if value:
                server.owners[params["key"]] = self
        elif sql.startswith("INSERT"):
            row = server.rows.setdefault(params["id"], asyncio.Lock())
            await row.acquire()
            self.held.append(row)
        return Mock(scalar_one=Mock(return_value=value))


OCEANBASE_VERSION = "5.7.25-OceanBase_CE-v4.4.2.1"


@pytest.mark.parametrize(("version", "row_statements"), [(OCEANBASE_VERSION, 2), ("8.4.0", 0)])
async def test_named_lock_rejects_while_held(version: str, row_statements: int) -> None:
    """持有者没结束时，第二个会话立即按锁忙返回，不去等占位行；只有 OceanBase 占用占位行。"""
    server = _LockServer(version, exclusive=True)
    db = server.database()
    async with db.locked_transaction("sms_code_send", "13900000000", row=SEND_LOCK_ROW):
        with pytest.raises(NamedLockBusyError):
            async with asyncio.timeout(1), db.locked_transaction("sms_code_send", "13900000000", row=SEND_LOCK_ROW):
                pass
    assert len([sql for sql in server.statements if "system_sms_code" in sql]) == row_statements
    assert server.owners == {} and server.invalidated == 0


async def test_oceanbase_first_concurrent_get_lock() -> None:
    """几个会话的 GET_LOCK 都返回 1 时，由占位行保证依次执行；没能按名字释放自己那把锁的连接作废，不还回连接池。"""
    server = _LockServer(OCEANBASE_VERSION, exclusive=False)
    db = server.database()
    inside = most = finished = 0

    async def send() -> None:
        nonlocal inside, most, finished
        async with db.locked_transaction("sms_code_send", "13900000000", row=SEND_LOCK_ROW):
            inside += 1
            most = max(most, inside)
            await asyncio.sleep(0.01)
            inside -= 1
        finished += 1

    async with asyncio.timeout(10):
        await asyncio.gather(*(send() for _ in range(6)))
    assert (most, finished) == (1, 6)
    assert server.invalidated == 5


def _sql(dialect: Dialect, stmt: Any) -> str:
    return str(stmt.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))


def test_find_in_set_per_dialect() -> None:
    stmt = select(table.c.id).where(find_in_set("a.cn", table.c.websites))
    assert "FIND_IN_SET('a.cn', t_demo.websites) > 0" in _sql(MY, stmt)
    assert "POSITION(',' || CAST('a.cn' AS VARCHAR) || ',' IN ',' || t_demo.websites || ',') > 0" in _sql(PG, stmt)
    # 到语句末尾为止：没有原生布尔的方言不能再补 `= 1`
    assert _sql(ORA, stmt).endswith("WHERE INSTR(',' || t_demo.websites || ',', ',' || 'a.cn' || ',') > 0")
    sql_server = _sql(MS, stmt)
    assert "WHERE CHARINDEX(',' + CAST(" in sql_server
    assert sql_server.endswith(" AS nvarchar(255)) + ',', ',' + t_demo.websites + ',') > 0")
    compiled = select(table.c.id).where(not_deleted(table)).compile(dialect=PG)
    assert "t_demo.deleted = %(deleted_1)s" in str(compiled)
    assert compiled.construct_params() == {"deleted_1": 0}


@pytest.mark.parametrize("read", [True, False])
def test_sql_server_row_lock_hint(read: bool) -> None:
    """SQL Server 没有 FOR UPDATE、FOR SHARE，SQLAlchemy 会静默忽略：必须换成更新锁提示。"""
    stmt = select(table.c.id).where(table.c.id == 1)
    assert "UPDLOCK" not in _sql(MS, stmt)
    assert "FROM t_demo WITH (UPDLOCK, ROWLOCK) \nWHERE t_demo.id = 1" in _sql(MS, stmt.with_for_update(read=read))


@pytest.mark.parametrize(("context", "identity_insert"), [(MS.execution_ctx_cls, 0), (MSExecutionContext, 1)])
def test_sql_server_explicit_id(context: Any, identity_insert: int) -> None:
    """带编号插入自增列：不像 SQLAlchemy 默认那样打开 IDENTITY_INSERT，由数据库报错。"""
    execution = context.__new__(context)
    execution.dialect, execution.isinsert = MS, True
    execution.execute_style = ExecuteStyle.EXECUTE
    execution.compiled = insert(table).values(id=5).compile(dialect=MS)
    execution.compiled_parameters, execution.parameters = [{"id": 5}], [(5,)]
    execution.statement, execution.cursor, execution.root_connection = str(execution.compiled), Mock(), Mock()
    execution.identifier_preparer = MS.identifier_preparer
    execution.pre_exec()
    assert execution.root_connection._cursor_execute.call_count == identity_insert


@pytest.mark.parametrize(
    "call",
    [
        lambda session: user_repository.lock_for_token(session, token_repository.GLOBAL_LOOKUP, 1),
        lambda session: social_repository.select_user(session, token_repository.GLOBAL_LOOKUP, 1, lock=True),
        lambda session: social_repository.lock_user(session, token_repository.GLOBAL_LOOKUP, 1),
        lambda session: token_repository.select_refresh_token(session, token_repository.GLOBAL_LOOKUP, "t", lock=True),
        lambda session: tenant_repository.select_by_id(session, 1, lock="update"),
        lambda session: tenant_repository.select_package(session, 1, lock="share"),
    ],
)
async def test_row_lock_without_limit(call: Any) -> None:
    """Oracle 的 FOR UPDATE 与行数限制同用报 ORA-02014：加锁查询不带 LIMIT。"""
    session = Mock(spec=AsyncSession)
    session.execute.return_value = Mock()
    await call(session)
    stmt = session.execute.await_args.args[0]
    assert stmt._limit_clause is None
    assert " FOR UPDATE" in str(stmt.compile(dialect=ORA))
    assert "WITH (UPDLOCK, ROWLOCK)" in str(stmt.compile(dialect=MS))


def test_java_double_and_float_bind() -> None:
    """Double、Float 列（固定 Java 9be291b8 经 HTTP + JDBC 两库实测，python/AGENTS.md 第 13 节）：MySQL 拒绝非有限数
    （Java 的 Connector/J 报 S1009、42S22，系统异常、不写库），PostgreSQL 照存；值按 float 传，不经 Decimal（asyncmy
    把 Decimal 写成定点数字，MySQL 截成 1e65）；Float 在 MySQL 按单精度的最短十进制写法传，读出按单精度取最短写法。"""
    double, single = JavaDouble(), JavaFloat()
    for value in (math.inf, -math.inf, math.nan):
        with pytest.raises(ValueError, match="not a valid numeric"):
            double.process_bind_param(value, MY)
        with pytest.raises(ValueError, match="not a valid numeric"):
            single.process_bind_param(value, MY)
        assert repr(double.process_bind_param(value, PG)) == repr(value)
        assert repr(single.process_bind_param(value, PG)) == repr(value)
    big = double.process_bind_param(1e100, MY)
    assert big == 1e100 and type(big) is float
    tenth = round_float32("0.1")
    assert single.process_bind_param(tenth, MY) == 0.1  # Connector/J 的 setFloat 按文本 0.1 发送
    assert single.process_bind_param(tenth, PG) == tenth  # pgjdbc 的 setFloat 传 float4
    assert double.process_bind_param(None, MY) is None and single.process_bind_param(None, PG) is None
    # 读出：PostgreSQL real 经 asyncpg 是单精度值的 double，double precision 列里是 setFloat 写入的同一值，都输出 0.1
    assert single.process_result_value(tenth, PG) == 0.1
    assert single.process_result_value(0.12345679104328156, PG) == 0.12345679
    assert single.process_result_value(0.123457, MY) == 0.123457
    assert math.isinf(single.process_result_value(math.inf, PG) or 0.0)
    assert double.process_result_value(Decimal("2.5"), MY) == 2.5


@pytest.mark.parametrize(
    ("number", "expected"),
    [("120001", (12, 1)), ("170012", (17, 12)), ("90624", (9, 6, 24))],
)
def test_postgres_compatible_version(number: str, expected: tuple[int, ...]) -> None:
    """金仓 PG 模式返回 120001，原生 PostgreSQL 10 前后的版本号编码不同。"""
    db = Database.connect("postgres://u:p@127.0.0.1:1/d", ZoneInfo("Asia/Shanghai"))
    connection = Mock()
    connection.exec_driver_sql.return_value.scalar_one.return_value = number
    assert db.engine.dialect._get_server_version_info(connection) == expected
    connection.exec_driver_sql.assert_called_once_with("SHOW server_version_num")


async def test_oracle_insert_uses_sequence() -> None:
    """Oracle 的表没有默认主键：请求里的编号不生效，取 `<表名>_seq` 的下一个值。"""
    session = Mock(spec=AsyncSession)
    session.get_bind.return_value.dialect = ORA
    session.execute.return_value = Mock(scalar_one=Mock(return_value=31))
    assert await insert_returning_id(session, insert(table).values(id=5, websites="a.cn")) == 31
    sequence, statement = (call.args[0] for call in session.execute.await_args_list)
    assert str(sequence) == "SELECT t_demo_seq.nextval FROM dual"
    assert statement.compile(dialect=ORA).params == {"id": 31, "websites": "a.cn"}


@pytest.mark.parametrize("lastrowid", [0, None, (1 << 64) - 5])
@pytest.mark.parametrize("rollback", [True, False])
async def test_negative_explicit_id_overflow(lastrowid: int | None, rollback: bool) -> None:
    """OceanBase 缺少生成键和 MySQL 返回无符号生成键时，负数编号的提交时机一致。"""
    session = Mock(spec=AsyncSession)
    session.get_bind.return_value.dialect = MY
    session.execute.return_value = Mock(lastrowid=lastrowid, inserted_primary_key=(-5,))
    with pytest.raises(GeneratedKeyOverflowError, match="18446744073709551611"):
        await insert_returning_id(session, insert(table).values(id=-5), rollback_on_key_overflow=rollback)
    session.execute.assert_awaited_once()
    if rollback:
        session.commit.assert_not_awaited()
    else:
        session.commit.assert_awaited_once_with()


@pytest.mark.parametrize(("key", "lastrowid"), [(7, 0), (0, 7), (None, 7), (7, 7)])
async def test_explicit_and_auto_increment_id(key: int | None, lastrowid: int) -> None:
    session = Mock(spec=AsyncSession)
    session.get_bind.return_value.dialect = MY
    session.execute.return_value = Mock(lastrowid=lastrowid, inserted_primary_key=(key,))
    assert await insert_returning_id(session, insert(table).values(id=key)) == 7
    session.commit.assert_not_awaited()
