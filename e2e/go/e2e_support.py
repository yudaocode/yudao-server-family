"""Go E2E 用例共用的辅助：HTTP 调用、本轮专用库 SQL、Redis 读取、AES-ECB 加密、现场创建的租户与管理员。

只通过 e2e/go/run.sh 导出的 E2E_* 环境变量访问本轮自建的容器与服务。用例里的 SQL 按 MySQL 写；
run.sh --db postgresql 时 run_sql 先改写成 PostgreSQL 可执行的语句（见 postgres_sql）。
共享的租户与登录断言之后由协调方抽到仓库根 e2e/。
"""

import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DOCKER_ENV_BLOCKLIST = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")


def env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"缺少环境变量 {name}，请通过 e2e/go/run.sh 运行")
    return value


def server_env():
    """run.sh --server-env 传给服务的配置，形如 {'YUDAO_CAPTCHA_ENABLE': 'false'}。

    run.sh 每行一项（值可含空格、不含换行）；同名多次时取最后一次（与 env 命令一致）。
    """
    result = {}
    for entry in os.environ.get("E2E_SERVER_ENV", "").split("\n"):
        if not entry:
            continue
        key, _, value = entry.partition("=")
        result[key] = value
    return result


# Go strconv.ParseBool 接受的写法（服务按它解析布尔配置）
_GO_TRUE = ("1", "t", "T", "TRUE", "true", "True")
_GO_FALSE = ("0", "f", "F", "FALSE", "false", "False")


def server_bool(name, default):
    """按服务的解析规则读取 --server-env 里的布尔配置；未设置或为空时取 default。"""
    value = server_env().get(name, "")
    if value == "":
        return default
    if value in _GO_TRUE:
        return True
    if value in _GO_FALSE:
        return False
    raise RuntimeError(f"{name}={value!r} 不是服务能解析的布尔值")


def captcha_enabled():
    """服务是否开启验证码（YUDAO_CAPTCHA_ENABLE，默认开启）。"""
    return server_bool("YUDAO_CAPTCHA_ENABLE", True)


def reused_ticket_code():
    """同一张验证码票据第二次登录的业务码：开启验证码时票据已消费（1002000004）；关闭时登录不校验票据（0）。"""
    return 1002000004 if captcha_enabled() else 0


def request(method, path, headers=None, body=None, raw=False, base_url=None, data=None, timeout=15):
    """调用服务，断言 HTTP 200 与 JSON 内容类型；`raw` 为真时返回 (状态, 响应头, 字节)。

    `body` 按 JSON 发送；`data` 为原始字节（由调用方设置 Content-Type）。`base_url` 默认 E2E_BASE_URL。`timeout` 为套接字
    读写超时（秒），请求要跨过服务端排空时限等长等待时由调用方按预算给出。
    """
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request((base_url or env("E2E_BASE_URL")) + path, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as response:
            payload = response.read()
            if raw:
                return response.status, response.headers, payload
            assert response.status == 200, response.status
            content_type = response.headers.get("Content-Type", "")
            assert content_type.startswith("application/json"), content_type
            return json.loads(payload.decode("utf-8"))
    except urllib.error.HTTPError as error:
        if raw:
            return error.code, error.headers, error.read()
        raise


def _docker(*args, input_bytes=None, extra_env=None):
    environment = {key: value for key, value in os.environ.items() if key not in _DOCKER_ENV_BLOCKLIST}
    environment.update(extra_env or {})
    result = subprocess.run(
        ["docker", "--context", env("E2E_DOCKER_CONTEXT"), *args],
        input=input_bytes, env=environment, capture_output=True, check=False, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError("docker 命令失败：" + result.stderr.decode("utf-8", "replace"))
    return result.stdout.decode("utf-8")


def is_postgres():
    """本轮数据库是否为 PostgreSQL（run.sh --db postgresql）。"""
    return os.environ.get("E2E_DB_KIND") == "postgresql"


def _split_statements(sql):
    """按字符串外的分号切分语句。"""
    statements, current, in_string = [], [], False
    for char in sql:
        if char == "'":
            in_string = not in_string
        if char == ";" and not in_string:
            statements.append("".join(current))
            current = []
        else:
            current.append(char)
    statements.append("".join(current))
    return [statement.strip() for statement in statements if statement.strip()]


_TOKEN_REWRITES = (
    (" AS SIGNED)", " AS BIGINT)"), (" AS UNSIGNED)", " AS BIGINT)"), (" AS CHAR)", " AS VARCHAR)"),
    ("LAST_INSERT_ID()", "lastval()"), ("NOW()", "LOCALTIMESTAMP"), ("CONNECTION_ID()", "pg_backend_pid()"),
)


def lock_key(name):
    """MySQL 命名锁（GET_LOCK）在 PostgreSQL 上换成 advisory 锁 (0, key)：key 由名称确定。"""
    return zlib.crc32(name.encode("utf-8")) & 0x7FFFFFFF


def _call_args(text, open_at):
    """text[open_at] 是左括号：返回顶层逗号分隔的参数与右括号之后的位置（跳过字符串与嵌套括号）。"""
    args, current, depth, in_string, index = [], [], 0, False, open_at + 1
    while index < len(text):
        char = text[index]
        if in_string:
            in_string = char != "'"
        elif char == "'":
            in_string = True
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                args.append("".join(current).strip())
                return args, index + 1
            depth -= 1
        elif char == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    raise ValueError("括号不配对：" + text)


def _hex(args):
    return f"UPPER(encode(convert_to(CAST({args[0]} AS VARCHAR), 'UTF8'), 'hex'))"


def _ifnull(args):
    # 第二个参数是字符串字面量（如 'NULL'）时，第一个参数先转成文本，COALESCE 两边类型一致
    if args[1].startswith("'"):
        return f"COALESCE(CAST({args[0]} AS VARCHAR), {args[1]})"
    return f"COALESCE({args[0]}, {args[1]})"


def _is_used_lock(args):
    return ("(SELECT MAX(pid) FROM pg_locks WHERE locktype = 'advisory' AND granted AND classid = 0 "
            f"AND objid = {lock_key(args[0].strip(chr(39)))} AND objsubid = 2)")


def _date_format(args):
    if args[1] != "'%Y-%m-%d %H:%i:%s'":
        raise ValueError("只改写 DATE_FORMAT(列, '%Y-%m-%d %H:%i:%s')：" + args[1])
    return f"to_char({args[0]}, 'YYYY-MM-DD HH24:MI:SS')"


_CALL_REWRITES = {
    "HEX": _hex,
    "IFNULL": _ifnull,
    "IF": lambda args: f"CASE WHEN {args[0]} THEN {args[1]} ELSE {args[2]} END",
    "IS_USED_LOCK": _is_used_lock,
    "DATE_FORMAT": _date_format,
}


def _rewrite_calls(text):
    """字符串外的 MySQL 函数调用（_CALL_REWRITES，名称大写、前面不是标识符字符）换成 PostgreSQL 写法，参数里的
    调用一并改写。"""
    out, index, in_string = [], 0, False
    while index < len(text):
        char = text[index]
        if in_string:
            in_string = char != "'"
            out.append(char)
            index += 1
            continue
        if char == "'":
            in_string = True
        elif not (index > 0 and (text[index - 1].isalnum() or text[index - 1] in "_.")):
            for name, rewrite in _CALL_REWRITES.items():
                if text.startswith(name + "(", index):
                    args, end = _call_args(text, index + len(name))
                    out.append(rewrite([_rewrite_calls(arg) for arg in args]))
                    index = end
                    break
            else:
                out.append(char)
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _rewrite_statement(statement):
    """整条语句的改写：DO SLEEP、DO GET_LOCK 与 KILL。

    GET_LOCK 超时为 0 时立即返回（会话级 advisory 锁）；超时为 n 秒时阻塞等锁，换成事务级 advisory 锁并把本事务的
    lock_timeout 设为 n 秒（MySQL 超时返回 0、PostgreSQL 超时报错）。两种写法的锁互相冲突。
    """
    sleep = re.fullmatch(r"DO SLEEP\((\d+(?:\.\d+)?)\)", statement)
    if sleep:
        return f"DO 'BEGIN PERFORM pg_sleep({sleep.group(1)}); END'"
    lock = re.fullmatch(r"DO GET_LOCK\('([^']+)', (\d+)\)", statement)
    if lock and lock.group(2) == "0":
        return f"DO 'BEGIN PERFORM pg_try_advisory_lock(0, {lock_key(lock.group(1))}); END'"
    if lock:
        return (f"DO 'BEGIN PERFORM set_config(''lock_timeout'', ''{lock.group(2)}s'', true); "
                f"PERFORM pg_advisory_xact_lock(0, {lock_key(lock.group(1))}); END'")
    kill = re.fullmatch(r"KILL (\d+)", statement)
    if kill:
        return f"SELECT pg_terminate_backend({kill.group(1)})"
    return statement


def _rewrite_tokens(statement):
    """字符串外：反引号换双引号，b'0' / b'1' 换成未定类型的字符串 '0' / '1'（int2 与 bool 列都接受）。"""
    out, index, in_string = [], 0, False
    while index < len(statement):
        char = statement[index]
        if in_string:
            out.append(char)
            if char == "'":
                in_string = False
        elif (char == "b" and statement[index + 1:index + 2] == "'" and statement[index + 2:index + 3] in ("0", "1")
              and statement[index + 3:index + 4] == "'"
              and not (index > 0 and (statement[index - 1].isalnum() or statement[index - 1] == "_"))):
            out.append("'" + statement[index + 2] + "'")
            index += 3
        elif char == "'":
            in_string = True
            out.append(char)
        elif char == "`":
            out.append('"')
        else:
            out.append(char)
        index += 1
    text = "".join(out)
    for old, new in _TOKEN_REWRITES:
        text = text.replace(old, new)
    # MySQL `列 + 0` 把 bit(1) 读成整数；PostgreSQL 的 bool 不能与整数相加，改成转换
    text = re.sub(r"\b([a-z_]+) \+ 0\b", r"CAST(\1 AS INTEGER)", text)
    # INTERVAL 1 MINUTE → INTERVAL '1 MINUTE'
    text = re.sub(r"\bINTERVAL (\d+) ([A-Z]+)\b", r"INTERVAL '\1 \2'", text)
    return _rewrite_calls(text)


# 实体的 @KeySequence 不是「<表名>_seq」的表（同 go/internal/framework/db 的 sequenceOverrides：Java 9be291b 的
# OAuth2RefreshTokenDO 与访问令牌共用序列）
SEQUENCE_OVERRIDES = {"system_oauth2_refresh_token": "system_oauth2_access_token_seq"}


def _add_sequence_id(statement):
    """`INSERT INTO t (cols) VALUES (..), (..)` 且 cols 不含 id 时，按表的序列（`<表名>_seq`，SEQUENCE_OVERRIDES 除外）
    补主键。"""
    upper = statement.upper()
    if not upper.startswith("INSERT INTO "):
        return statement
    open_at = statement.find("(")
    close_at = statement.find(")", open_at)
    if open_at < 0 or close_at < 0:
        return statement
    table = statement[len("INSERT INTO "):open_at].strip().strip('"')
    columns = statement[open_at + 1:close_at]
    if any(column.strip().strip('"').lower() == "id" for column in columns.split(",")):
        return statement
    after = statement[close_at + 1:]
    values_at = after.upper().find("VALUES")
    if values_at < 0 or after[:values_at].strip():
        return statement
    out, depth, in_string = [], 0, False
    for char in after[values_at + len("VALUES"):]:
        if in_string:
            in_string = char != "'"
            out.append(char)
            continue
        if char == "'":
            in_string = True
        out.append(char)
        if char == "(":
            if depth == 0:
                out.append(f"nextval('{SEQUENCE_OVERRIDES.get(table, table + '_seq')}'), ")
            depth += 1
        elif char == ")":
            depth -= 1
    return f"{statement[:open_at].rstrip()} (id, {columns}) VALUES{''.join(out)}"


def postgres_sql(sql):
    """按 MySQL 写的用例 SQL 改写成 PostgreSQL 可执行的语句。"""
    return ";\n".join(_add_sequence_id(_rewrite_tokens(_rewrite_statement(statement)))
                      for statement in _split_statements(sql)) + ";"


def _bool_cell(value):
    """psql 把布尔值输出为 t/f；按 MySQL 客户端的 1/0 返回（用例不会选出内容恰为 t、f 的文本列）。"""
    return {"t": "1", "f": "0"}.get(value, value)


def run_sql(sql, rewrite=True):
    """在本轮专用库执行 SQL，返回以制表符分隔的结果行（NULL 输出为 NULL）。

    PostgreSQL 上先把按 MySQL 写的 SQL 改写（postgres_sql）；rewrite=False 时原样执行（用例给出的 PostgreSQL 语句）。
    """
    if is_postgres():
        output = _docker(
            "exec", "-i", "-e", "PGPASSWORD", env("E2E_DB_CONTAINER"), "psql", "-X", "-q", "-A", "-t",
            "-F", "\t", "-P", "null=NULL", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
            "-U", env("E2E_DB_USER"), "-d", env("E2E_DB_NAME"),
            input_bytes=(postgres_sql(sql) if rewrite else sql).encode("utf-8"),
            extra_env={"PGPASSWORD": env("E2E_DB_PASSWORD")},
        )
        return [[_bool_cell(value) for value in line.split("\t")] for line in output.splitlines()]
    else:
        output = _docker(
            "exec", "-i", "-e", "MYSQL_PWD", env("E2E_DB_CONTAINER"), "mysql", "--protocol=TCP", "-h127.0.0.1",
            "-u" + env("E2E_DB_USER"), "--default-character-set=utf8mb4", "-N", "-B", env("E2E_DB_NAME"),
            input_bytes=sql.encode("utf-8"), extra_env={"MYSQL_PWD": env("E2E_DB_PASSWORD")},
        )
    return [line.split("\t") for line in output.splitlines()]


class RowLock:
    """另一个会话加锁（默认锁住一行），直到 release：KILL 该会话，事务回滚、锁释放。

    lock_sql 成功后再取一把命名锁作为「已持锁」的信号，IS_USED_LOCK 同时给出该会话的连接编号；该会话持锁至多 50 秒
    （之后自行提交退出）。lock_sql 为 "SELECT 1" 时只持有这把命名锁，可作闸门（test_system_admin.GatedSession）。
    """

    def __init__(self, table, row_id, lock_sql=None):
        self.name = "e2e_hold_" + secrets.token_hex(4)
        lock_sql = lock_sql or f"SELECT id FROM {table} WHERE id = {row_id} FOR UPDATE"
        sql = f"BEGIN; {lock_sql}; DO GET_LOCK('{self.name}', 0); DO SLEEP(50); COMMIT;"
        self.thread = threading.Thread(target=self._run, args=(sql,), daemon=True)
        self.thread.start()
        self.released = False
        deadline = time.monotonic() + 30
        while True:
            holder = run_sql(f"SELECT IFNULL(IS_USED_LOCK('{self.name}'), 0);")[-1][0]
            if holder != "0":
                self.connection = int(holder)
                return
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise AssertionError("后台会话没有拿到锁")
            time.sleep(0.05)

    @staticmethod
    def _run(sql):
        try:
            run_sql(sql)
        except Exception:  # release 时 KILL 了该会话
            pass

    def release(self):
        """KILL 该会话（可重复调用），等它结束，60 秒内线程仍在时抛出。会话已自行结束（持锁 50 秒到期）时 MySQL 的
        KILL 报连接不存在（ERROR 1094 Unknown thread id），照样等线程结束；Docker 或数据库的其它失败直接抛出、released
        保持 False（再调用会重试 KILL），不因后台线程恰好结束而被吞掉。调用方自己批量 KILL 后把 released 置 True，再调用
        release 只等线程并核对。"""
        if not self.released:
            try:
                run_sql(f"KILL {self.connection};")
            except RuntimeError as error:
                if "Unknown thread id" not in str(error):
                    raise
            self.released = True
        self.thread.join(timeout=60)
        if self.thread.is_alive():
            raise AssertionError(f"持锁会话 {self.connection} 在 60 秒内没有结束")


def _mysql_root(sql):
    """在本轮专用 MySQL 容器里以 root 执行只读诊断查询（performance_schema 的锁等待表需要全局权限，用例账号只有
    本库权限）；root 口令只在容器内的环境变量里展开。"""
    output = _docker("exec", "-i", env("E2E_DB_CONTAINER"), "sh", "-c",
                     'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql --protocol=TCP -h127.0.0.1 -uroot -N -B',
                     input_bytes=sql.encode("utf-8"))
    return [line.split("\t") for line in output.splitlines()]


def wait_blocked_update(table, timeout=30, statement="UPDATE", holder=None, metadata=False):
    """等到另一个会话的语句阻塞在该表（另一个会话持有行锁、间隙锁、表锁）。

    statement 为语句开头：UPDATE、INSERT INTO（GORM 写法，表名带引号）、DELETE FROM（表名带不带引号都认）；为 SELECT
    时认对该表加锁的查询（SELECT … FROM 表 … FOR SHARE / FOR UPDATE）。PostgreSQL 只认正在等锁（wait_event_type 为
    Lock）的会话；MySQL 的 PROCESSLIST 没有等锁标志，按语句仍在执行判断，调用方要保证此时确有会话持有冲突的锁。

    holder 为持锁会话的连接编号（MySQL 的 CONNECTION_ID、PostgreSQL 的 pid）时只认被它挡住的语句：PostgreSQL 要求
    pg_blocking_pids 含 holder；MySQL 按 performance_schema.data_lock_waits 要求该语句在等 holder 持有的 InnoDB
    该表的锁（行锁、间隙锁；LOCK TABLES 的表锁不在其中）。同表别的会话挡住的语句、执行中尚未等锁的语句都不算。

    metadata 为真（只用于 MySQL，须给 holder）时改认元数据锁（LOCK TABLES）：performance_schema.metadata_locks 里该语句
    的线程对这张表的锁为 PENDING、状态为 Waiting for table metadata lock，且 holder 的线程持有（GRANTED）这张表的锁。
    """
    if metadata and (is_postgres() or holder is None):
        raise ValueError("metadata 只用于 MySQL，且要给出持锁会话 holder")
    q = '"' if is_postgres() else "`"
    if statement == "SELECT":
        patterns = [f"SELECT %FROM {q}{table}{q}%FOR %"]
    else:
        patterns = [f"{statement} {q}{table}{q}%", f"{statement} {table} %"]
    column = "query" if is_postgres() else ("r.PROCESSLIST_INFO" if holder is not None else "INFO")
    like = " OR ".join(f"{column} LIKE '{pattern}'" for pattern in patterns)

    def query(sql):
        return run_sql(sql, rewrite=False)

    if is_postgres():
        blocked_by = f"AND {int(holder)} = ANY(pg_blocking_pids(pid)) " if holder is not None else ""
        sql = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
               f"AND wait_event_type = 'Lock' {blocked_by}AND ({like});")
    elif metadata:
        schema = env("E2E_DB_NAME")
        sql = ("SELECT COUNT(*) FROM performance_schema.metadata_locks p "
               "JOIN performance_schema.threads r ON r.THREAD_ID = p.OWNER_THREAD_ID "
               "JOIN performance_schema.metadata_locks g ON g.OBJECT_TYPE = p.OBJECT_TYPE "
               "AND g.OBJECT_SCHEMA = p.OBJECT_SCHEMA AND g.OBJECT_NAME = p.OBJECT_NAME AND g.LOCK_STATUS = 'GRANTED' "
               "JOIN performance_schema.threads b ON b.THREAD_ID = g.OWNER_THREAD_ID "
               f"WHERE p.OBJECT_TYPE = 'TABLE' AND p.OBJECT_SCHEMA = '{schema}' AND p.OBJECT_NAME = '{table}' "
               f"AND p.LOCK_STATUS = 'PENDING' AND b.PROCESSLIST_ID = {int(holder)} "
               f"AND r.PROCESSLIST_STATE = 'Waiting for table metadata lock' AND ({like});")
        query = _mysql_root
    elif holder is not None:
        sql = ("SELECT COUNT(*) FROM performance_schema.data_lock_waits w "
               "JOIN performance_schema.data_locks l ON l.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID "
               "JOIN performance_schema.threads r ON r.THREAD_ID = w.REQUESTING_THREAD_ID "
               "JOIN performance_schema.threads b ON b.THREAD_ID = w.BLOCKING_THREAD_ID "
               f"WHERE b.PROCESSLIST_ID = {int(holder)} AND l.OBJECT_SCHEMA = '{env('E2E_DB_NAME')}' "
               f"AND l.OBJECT_NAME = '{table}' AND ({like});")
        query = _mysql_root
    else:
        sql = f"SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND ({like});"
    deadline = time.monotonic() + timeout
    while int(query(sql)[-1][0]) == 0:
        if time.monotonic() > deadline:
            raise AssertionError(f"没有观察到阻塞在 {table} 的 {statement}"
                                 + (f"（被连接 {holder} 挡住）" if holder is not None else ""))
        time.sleep(0.05)


def redis_get(key):
    """读取本轮专用 Redis 的字符串值，不存在时为 None。"""
    output = _docker(
        "exec", "-e", "REDISCLI_AUTH", env("E2E_REDIS_CONTAINER"), "redis-cli", "--raw", "GET", key,
        extra_env={"REDISCLI_AUTH": env("E2E_REDIS_PASSWORD")},
    )
    value = output.rstrip("\n")
    return value or None


def redis_ttl(key):
    """键的剩余秒数；不存在为 -2，没有过期时间为 -1。"""
    output = _docker(
        "exec", "-e", "REDISCLI_AUTH", env("E2E_REDIS_CONTAINER"), "redis-cli", "--raw", "TTL", key,
        extra_env={"REDISCLI_AUTH": env("E2E_REDIS_PASSWORD")},
    )
    return int(output.strip())


def aes_encrypt(plain, key):
    """前端 aesEncrypt：AES-128-ECB + PKCS7，标准 Base64（用本机 openssl，不引第三方库）。"""
    result = subprocess.run(
        ["openssl", "enc", "-aes-128-ecb", "-K", key.encode("ascii").hex(), "-base64", "-A"],
        input=plain.encode("utf-8"), capture_output=True, check=True, timeout=30,
    )
    return result.stdout.decode("ascii").strip()


def sql_string(value):
    """字符串字面量：MySQL 默认把反斜杠当转义符；PostgreSQL（standard_conforming_strings）不转义反斜杠。"""
    if is_postgres():
        return "'" + value.replace("'", "''") + "'"
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def json_long(value):
    """Java JsonUtils 输出 Long：严格落在 ±(2^53-1) 之间时为数字，等于边界或超出时为字符串（根规范第 4 节）。"""
    number = int(value)
    return number if -(2 ** 53 - 1) < number < 2 ** 53 - 1 else str(number)


def bcrypt_hash(password):
    """BCrypt 哈希（强度 10），用本机 htpasswd 生成；$2y$ 与 Spring 的 $2a$ 算法相同，统一写成 $2a$。"""
    result = subprocess.run(["htpasswd", "-nbBC", "10", "e2e", password], capture_output=True, check=True, timeout=30)
    return "$2a$" + result.stdout.decode("ascii").strip().split(":", 1)[1][4:]


def create_tenant(name, status=0, expire="2099-01-01 00:00:00", website="", deleted=False):
    """现场创建租户（套餐 0 即系统租户），返回编号字符串。"""
    deleted_bit = "b'1'" if deleted else "b'0'"
    rows = run_sql(
        "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count, "
        f"deleted) VALUES ({sql_string(name)}, 'e2e', {status}, {sql_string(website)}, 0, '{expire}', 100, "
        f"{deleted_bit}); SELECT LAST_INSERT_ID();")
    return rows[-1][0]


def create_user(tenant_id, username, password, status=0):
    """在租户下现场创建管理员用户（不分配角色），返回用户编号字符串。"""
    rows = run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
                   f"({sql_string(username)}, {sql_string(bcrypt_hash(password))}, {sql_string(username)}, "
                   f"{status}, {tenant_id}); SELECT LAST_INSERT_ID();")
    return rows[-1][0]


def create_role(tenant_id, code, status=0, name="e2e 角色"):
    """在租户下现场创建角色，返回角色编号字符串。"""
    return run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, "
                   f"tenant_id) VALUES ({sql_string(name)}, {sql_string(code)}, 0, 1, '', {status}, 1, {tenant_id}); "
                   "SELECT LAST_INSERT_ID();")[-1][0]


def grant_role(user_id, role_id, tenant_id):
    """写一条 system_user_role（tenant_id 由调用方指定，可以故意写成别的租户）。"""
    run_sql(f"INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES ({user_id}, {role_id}, {tenant_id});")


def create_menu(name, permission, menu_type=2, status=0, path="", component=None, component_name=None,
                icon="#", visible=True, keep_alive=True, always_show=True, sort=0):
    """现场创建菜单（system_menu 没有租户列，全局可见），返回菜单编号字符串。"""
    def text(value):
        return "NULL" if value is None else sql_string(value)

    def bit(value):
        return "b'1'" if value else "b'0'"

    return run_sql(
        "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, component, component_name, "
        f"status, visible, keep_alive, always_show) VALUES ({sql_string(name)}, {sql_string(permission)}, "
        f"{menu_type}, {sort}, 0, {text(path)}, {text(icon)}, {text(component)}, {text(component_name)}, {status}, "
        f"{bit(visible)}, {bit(keep_alive)}, {bit(always_show)}); SELECT LAST_INSERT_ID();")[-1][0]


def grant_menu(role_id, menu_id, tenant_id):
    """写一条 system_role_menu（tenant_id 由调用方指定，可以故意写成别的租户）。"""
    run_sql(f"INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES ({role_id}, {menu_id}, {tenant_id});")


def create_admin(tenant_id, username, password):
    """在租户下现场创建超级管理员（角色编码 super_admin 拥有全部权限），返回用户编号。"""
    user_id = create_user(tenant_id, username, password)
    grant_role(user_id, create_role(tenant_id, "super_admin", name="e2e 超级管理员"), tenant_id)
    return int(user_id)


_ROOT = None


def root_admin():
    """本进程的根管理员：现场创建的系统租户与超级管理员，各用例不依赖种子账号。"""
    global _ROOT
    if _ROOT is None:
        suffix = secrets.token_hex(4)
        tenant_id = create_tenant("e2e-root-" + suffix)
        username, password = "e2eroot" + suffix, "Pw" + secrets.token_hex(6)
        user_id = create_admin(tenant_id, username, password)
        _ROOT = {"tenant_id": tenant_id, "username": username, "password": password, "user_id": user_id}
    return _ROOT
