"""访问日志与错误日志查询。"""

import time

from e2e_support import is_postgres, is_sqlserver, run_sql, sql_string
from test_system_admin import error, tag

NOT_FOUND = error(1_001_002_000, "API 错误日志不存在")
PROCESSED = error(1_001_002_001, "API 错误日志已处理")

ACCESS_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                  "user_ip", "operate_module", "operate_name", "operate_type", "result_code", "result_msg", "creator",
                  "tenant_id", "duration >= 0", "end_time >= begin_time"]
ERROR_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                 "exception_name", "exception_message", "exception_root_cause_message", "exception_class_name",
                 "exception_file_name", "exception_method_name", "exception_line_number > 0",
                 "exception_stack_trace", "process_status", "process_user_id", "creator", "tenant_id"]


def _scalar(column):
    """比较表达式在 PostgreSQL 是布尔值（转文本为 true/false），先转成整数，与 MySQL 的 1/0 一致。"""
    if is_postgres() and any(op in column for op in (" >= ", " > ", " <= ", " < ", " = ", " IS ")):
        return f"CAST(({column}) AS INTEGER)"
    return f"({column})"


def select_hex(table, columns, where):
    """按列读出一行行字典：文本列用 HEX 取回，避免 mysql -B 转义反斜杠与换行。"""
    if is_sqlserver():
        # SQL Server 不支持 SELECT 列表里的布尔谓词，也不需要 MySQL 的 HEX 转义。
        exprs = [
            f"CASE WHEN {c} THEN '1' ELSE '0' END" if any(op in c for op in (" >= ", " > ", " <= ", " < ", " = ", " IS "))
            else f"CASE WHEN {c} IS NULL THEN 'NULL' ELSE CONVERT(VARCHAR(MAX), {c}) END"
            for c in columns
        ]
        rows = run_sql(f"SELECT {', '.join(exprs)} FROM {table} WHERE {where} ORDER BY id;")
        return [{c: None if v == "NULL" else v for c, v in zip(columns, row)} for row in rows]
    exprs = [f"IF(({c}) IS NULL, 'NULL', HEX(CAST({_scalar(c)} AS CHAR)))" for c in columns]
    rows = run_sql(f"SELECT {', '.join(exprs)} FROM {table} WHERE {where} ORDER BY id;")
    result = []
    for row in rows:
        result.append({c: None if v == "NULL" else bytes.fromhex(v).decode("utf-8") for c, v in zip(columns, row)})
    return result


def wait_rows(table, columns, where, count=1):
    """日志异步写入：轮询到条数够了为止（最多 10 秒）。"""
    deadline = time.time() + 10
    while True:
        rows = select_hex(table, columns, where)
        if len(rows) >= count or time.time() > deadline:
            return rows
        time.sleep(0.1)


def ua_marker():
    return "e2e-apilog-" + tag()


def access_rows(agent, count=1):
    return wait_rows("infra_api_access_log", ACCESS_COLUMNS, f"user_agent = {sql_string(agent)}", count)


def error_rows(agent, count=1):
    return wait_rows("infra_api_error_log", ERROR_COLUMNS, f"user_agent = {sql_string(agent)}", count)
