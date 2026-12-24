"""把按 MySQL 写的用例 SQL 改写成 SQL Server（T-SQL）。只覆盖用例实际用到的写法。"""

import re

from support.sql_text import map_outside_strings, rewrite_calls, split_statements

_UTF8 = "Latin1_General_100_CI_AS_SC_UTF8"

_TOKENS = (
    (r"\bAS SIGNED\)", "AS BIGINT)"), (r"\bAS UNSIGNED\)", "AS BIGINT)"), (r"\bAS CHAR\)", "AS NVARCHAR(4000))"),
    (r"\bLAST_INSERT_ID\(\)", "CAST(SCOPE_IDENTITY() AS BIGINT)"), (r"\bNOW\(\d?\)", "SYSDATETIME()"),
    (r"\bCONNECTION_ID\(\)", "@@SPID"),
    # 用例写成 b'0'、b'1' 的位值，字符串在分段时已经拆开，这里只剩前缀
    (r"\bb$", ""),
    # MySQL `列 + 0` 把 bit(1) 读成整数
    (r"\b([a-z_]+) \+ 0\b", r"CAST(\1 AS INT)"),
    (r"(\S+) - INTERVAL (\d+) ([A-Z]+)\b", r"DATEADD(\3, -\2, \1)"),
    (r"(\S+) \+ INTERVAL (\d+) ([A-Z]+)\b", r"DATEADD(\3, \2, \1)"),
)


def _date_format(args):
    if args[1] != "'%Y-%m-%d %H:%i:%s'":
        raise ValueError("只改写 DATE_FORMAT(列, '%Y-%m-%d %H:%i:%s')：" + args[1])
    return f"CONVERT(VARCHAR(19), {args[0]}, 120)"


def _ifnull(args):
    if args[1].startswith("'"):
        return f"COALESCE(CAST({args[0]} AS NVARCHAR(4000)), {args[1]})"
    return f"COALESCE({args[0]}, {args[1]})"


def _is_used_lock(args):
    # 锁名写在 resource_description 的方括号里，最多保留前 32 个字符
    name = args[0].strip("'")[:32]
    return ("(SELECT MAX(request_session_id) FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION' "
            f"AND request_status = 'GRANT' AND CHARINDEX('[{name}', resource_description) > 0)")


_CALLS = {
    # MySQL 的 HEX 取 UTF-8 字节，nvarchar 直接转二进制得到的是 UTF-16
    "HEX": lambda args: f"CONVERT(VARCHAR(MAX), CAST(CAST(CAST({args[0]} AS NVARCHAR(MAX)) COLLATE {_UTF8} AS VARCHAR(MAX)) "
                        "AS VARBINARY(MAX)), 2)",
    "IFNULL": _ifnull,
    "IF": lambda args: f"CASE WHEN {args[0]} THEN {args[1]} ELSE {args[2]} END",
    "IS_USED_LOCK": _is_used_lock,
    "DATE_FORMAT": _date_format,
}


def _delay(seconds):
    whole, _, fraction = seconds.partition(".")
    return f"WAITFOR DELAY '00:{int(whole) // 60:02d}:{int(whole) % 60:02d}.{(fraction + '000')[:3]}'"


def _statement(statement):
    """整条语句的改写：事务边界、等待、命名锁。"""
    if statement.upper() in ("BEGIN", "START TRANSACTION"):
        return "BEGIN TRANSACTION"
    sleep = re.fullmatch(r"DO SLEEP\((\d+(?:\.\d+)?)\)", statement)
    if sleep:
        return _delay(sleep.group(1))
    lock = re.fullmatch(r"DO GET_LOCK\('([^']+)', (\d+)\)", statement)
    if lock:
        return (f"EXEC sp_getapplock @Resource = '{lock.group(1)}', @LockMode = 'Exclusive', @LockOwner = 'Session', "
                f"@LockTimeout = {int(lock.group(2)) * 1000}")
    return _limit_and_lock(statement)


def _limit_and_lock(statement):
    """末尾的 FOR UPDATE、FOR SHARE 换成表提示，LIMIT n 换成 TOP (n)。只处理单表查询。"""
    lock = re.search(r"\s+(FOR UPDATE|FOR SHARE)(?: NOWAIT)?$", statement)
    if lock:
        # UPDLOCK 与共享锁相容，FOR UPDATE 要用 XLOCK 才能与 FOR SHARE 互斥
        hints = ["XLOCK" if lock.group(1) == "FOR UPDATE" else "REPEATABLEREAD", "ROWLOCK"]
        if lock.group(0).endswith("NOWAIT"):
            hints.append("NOWAIT")
        statement, count = re.subn(r"\bFROM ([`\w]+)", rf"FROM \1 WITH ({', '.join(hints)})", statement[:lock.start()], count=1)
        if not count:
            raise ValueError("加锁查询没有表名：" + statement)
    limit = re.search(r"\s+LIMIT (\d+)$", statement)
    if limit:
        statement = re.sub(r"^SELECT ", f"SELECT TOP ({limit.group(1)}) ", statement[:limit.start()], count=1)
    return statement


def _tokens(text):
    for old, new in _TOKENS:
        text = re.sub(old, new, text)
    # 反引号成对换成方括号，不依赖 QUOTED_IDENTIFIER
    return re.sub(r"`([^`]+)`", r"[\1]", text)


def sqlserver_sql(sql):
    statements = [rewrite_calls(_statement(item), _CALLS) for item in split_statements(sql)]
    # 字符串按 nvarchar 传，中文不受数据库代码页影响
    return ";\n".join(map_outside_strings(item, _tokens, lambda text: "N" + text) for item in statements) + ";"
