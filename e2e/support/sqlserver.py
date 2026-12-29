"""把按 MySQL 写的用例 SQL 改写成 SQL Server（T-SQL）。只覆盖用例实际用到的写法。"""

import re

from support.sql_text import map_outside_strings, rewrite_calls, split_statements

_UTF8 = "Latin1_General_100_CI_AS_SC_UTF8"

_TOKENS = (
    (r"\bAS SIGNED\)", "AS BIGINT)"), (r"\bAS UNSIGNED\)", "AS BIGINT)"), (r"\bAS CHAR\)", "AS NVARCHAR(4000))"),
    (r"\bLENGTH\(", "DATALENGTH("),
    (r"\bTRUE\b", "1"), (r"\bFALSE\b", "0"),
    (r"\bUTC_TIMESTAMP\(\)", "SYSUTCDATETIME()"), (r"\bTIMESTAMPDIFF\(", "DATEDIFF("),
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


def _if(args):
    condition = args[0].strip()
    if "CASE WHEN" in condition.upper():
        condition = f"({condition}) = 1"
    wrapped = re.fullmatch(r"\((.+)\)\s+IS\s+(NOT\s+)?NULL", condition, flags=re.IGNORECASE)
    if wrapped:
        condition = f"{wrapped.group(1)} IS {'NOT ' if wrapped.group(2) else ''}NULL"
    elif re.search(r"\b(?:IS\s+NOT|IS)\s+NULL$", condition, flags=re.IGNORECASE) and re.search(r"[<>=]", condition):
        condition = "1 = 1" if re.search(r"IS\s+NOT\s+NULL$", condition, flags=re.IGNORECASE) else "1 = 0"
    return f"CASE WHEN {condition} THEN {args[1]} ELSE {args[2]} END"


_CALLS = {
    # MySQL 的 HEX 取 UTF-8 字节，nvarchar 直接转二进制得到的是 UTF-16
    "HEX": lambda args: f"CONVERT(VARCHAR(MAX), CAST(CAST(CAST({args[0]} AS NVARCHAR(MAX)) COLLATE {_UTF8} AS VARCHAR(MAX)) "
                        "AS VARBINARY(MAX)), 2)",
    "IFNULL": _ifnull,
    "CONVERT_TZ": lambda args: f"CAST(SWITCHOFFSET(TODATETIMEOFFSET({args[0]}, {args[1]}), {args[2]}) AS DATETIME2)",
    "UNIX_TIMESTAMP": lambda args: f"DATEDIFF_BIG(MILLISECOND, '19700101', {args[0]}) / 1000.0",
    "IF": _if,
    "IS_USED_LOCK": _is_used_lock,
    "DATE_FORMAT": _date_format,
}


def _delay(seconds):
    whole, _, fraction = seconds.partition(".")
    # WAITFOR 只到毫秒，原语句留在注释里，供 session_wait_sql 按本次的随机尾数定位会话
    return (f"WAITFOR DELAY '00:{int(whole) // 60:02d}:{int(whole) % 60:02d}.{(fraction + '000')[:3]}' "
            f"/* DO SLEEP({seconds}) */")


def session_wait_sql(statement):
    """查询正停在 statement（DO SLEEP 或阻塞的 DO GET_LOCK）的会话编号。加锁语句按锁名定位，且只认在等应用锁的会话。"""
    marker = statement.split("'")[1] if "'" in statement else f"/* {statement} */"
    waiting = "r.wait_resource LIKE 'APPLICATION:%'" if "'" in statement else "r.wait_type = 'WAITFOR'"
    return ("SELECT r.session_id FROM sys.dm_exec_requests r "
            "CROSS APPLY sys.dm_exec_input_buffer(r.session_id, r.request_id) b "
            f"WHERE r.session_id <> @@SPID AND {waiting} AND CHARINDEX('{marker}', b.event_info) > 0;")


def lock_wait_sql(table, statement, holder=None):
    """查询正被行锁挡在该表上的语句数，参数同 e2e_support.wait_blocked_update。"""
    normalized = "LOWER(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(t.text, '\"', ''), '[', ''), ']', ''), CHAR(13), ''), CHAR(10), ' '))"
    if statement == "SELECT":
        # 普通快照读没有表提示，Java/Go 的事务查询会被 TABLOCKX 挡住；
        # 按 FROM 表名定位，不能要求必须出现 WITH（只有加锁读才有表提示）。
        patterns = [f"%select %from {table}%"]
    else:
        patterns = [f"%{statement.lower()} {table} %", f"%{statement.lower()} {table}(%"]
    like = " OR ".join(f"{normalized} LIKE '{pattern}'" for pattern in patterns)
    blocker = f"AND r.blocking_session_id = {int(holder)} " if holder is not None else ""
    # SQL Server may expose the blocked request text as the inner prepared statement
    # (or an empty text) while it is waiting. The blocking session is the reliable
    # association for this isolated probe, so keep the SQL text filter only when no
    # holder was supplied.
    text_filter = f"AND ({like}) " if holder is None else ""
    return ("SELECT COUNT(*) FROM sys.dm_exec_requests r CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
            f"WHERE r.session_id <> @@SPID AND r.wait_type LIKE 'LCK%' {blocker}{text_filter};")


def _statement(statement):
    """整条语句的改写：事务边界、等待、命名锁。"""
    if statement.upper() in ("BEGIN", "START TRANSACTION"):
        return "BEGIN TRANSACTION"
    lock_tables = re.fullmatch(r"LOCK TABLES\s+([`\w]+)\s+(?:READ|WRITE)", statement, re.IGNORECASE)
    if lock_tables:
        # SQL Server 没有 LOCK TABLES。用一个显式事务中的表级排它锁保持同样的
        # E2E 语义，让后续 INSERT/UPDATE 真正等待到该会话提交或回滚。
        table = lock_tables.group(1).strip("`")
        return f"BEGIN TRANSACTION; SELECT TOP (1) 1 AS e2e_lock FROM [{table}] WITH (TABLOCKX)"
    if statement.upper() == "UNLOCK TABLES":
        return "COMMIT TRANSACTION"
    sleep = re.fullmatch(r"DO SLEEP\((\d+(?:\.\d+)?)\)", statement)
    if sleep:
        return _delay(sleep.group(1))
    lock = re.fullmatch(r"DO GET_LOCK\('([^']+)', (\d+)\)", statement)
    if lock:
        return (f"EXEC sp_getapplock @Resource = '{lock.group(1)}', @LockMode = 'Exclusive', @LockOwner = 'Session', "
                f"@LockTimeout = {int(lock.group(2)) * 1000}")
    release = re.fullmatch(r"DO RELEASE_LOCK\('([^']+)'\)", statement)
    if release:
        return f"EXEC sp_releaseapplock @Resource = '{release.group(1)}', @LockOwner = 'Session'"
    insert = re.match(r"INSERT INTO ((?:system|infra)_\w+)\s*\(id,", statement, re.IGNORECASE)
    if insert:
        table = insert.group(1)
        return f"SET IDENTITY_INSERT {table} ON; {statement}; SET IDENTITY_INSERT {table} OFF"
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
    text = re.sub(r"`([^`]+)`", r"[\1]", text)
    # MySQL 的 IF((比较表达式) IS NULL, ...) 可能在函数展开后留下布尔值判断。
    text = re.sub(r"CASE WHEN (CASE WHEN .*? END) THEN", r"CASE WHEN (\1) = 1 THEN", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\w+)\s+>=\s+CASE WHEN (\w+) IS NULL THEN 1 ELSE 0 END", r"\1 >= \2", text, flags=re.IGNORECASE)
    text = re.sub(r"CAST\(\((\w+)\s*(>=|<=|<>|=|>)\s*(\w+)\)\s+AS", r"CAST(CASE WHEN \1 \2 \3 THEN 1 ELSE 0 END AS", text, flags=re.IGNORECASE)
    text = re.sub(r"\b([A-Za-z_]\w*\s*(?:>=|<=|<>|=|>)\s*[-\w.]+)\s+IS\s+NULL\b", "1 = 0", text, flags=re.IGNORECASE)
    return text


def _select_predicates(text):
    """SQL Server 不允许在 SELECT 列表直接返回 IS NULL / LIKE 谓词，转成 0/1。"""
    match = re.match(r"(?is)(\s*SELECT\s+)(.*?)(\s+FROM\s+)", text)
    if not match:
        return text
    projection = match.group(2)
    # 只改写独立的查询列，不改 CASE WHEN 里的谓词。
    projection = re.sub(
        r"(^|,\s*)([a-z_]\w*(?:\.\w+)?\s+(?:IS (?:NOT )?NULL|(?:LIKE|<>|>|>=)\s+(?:'(?:[^']|'')*'|\d+)))(?=,|$)",
        r"\1CASE WHEN \2 THEN 1 ELSE 0 END", projection, flags=re.IGNORECASE,
    )
    return match.group(1) + projection + match.group(3) + text[match.end():]


def sqlserver_sql(sql):
    statements = [_select_predicates(rewrite_calls(_statement(item), _CALLS)) for item in split_statements(sql)]
    # 字符串按 nvarchar 传，中文不受数据库代码页影响
    return ";\n".join(map_outside_strings(item, _tokens, lambda text: "N" + text) for item in statements) + ";"
