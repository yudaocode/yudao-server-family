"""Node.js 服务 E2E 用例共用的辅助：HTTP 调用、本轮专用库 SQL、Redis 读取、AES-ECB 加密、现场创建的租户与管理员。

只通过 e2e/nodejs/run.sh 导出的 E2E_* 环境变量访问本轮自建的容器与服务。数据库为 MySQL 或 PostgreSQL
（run.sh --db）：用例按 MySQL 写的 SQL 在 PostgreSQL 上由 run_sql 改写（同 e2e/go 的 postgres_sql）。
断言沿用 e2e/go 的同名用例（同一 Java 基线），共享的租户与登录断言之后由协调方抽到仓库根 e2e/。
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
        raise RuntimeError(f"缺少环境变量 {name}，请通过 e2e/nodejs/run.sh 运行")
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


# nodejs/src/config.ts 接受的写法（Spring StringToBooleanConverter）：去掉首尾空白、不区分大小写
_TRUE = ("true", "on", "yes", "1")
_FALSE = ("false", "off", "no", "0")


def server_bool(name, default):
    """按服务的解析规则读取 --server-env 里的布尔配置；未设置或为空时取 default。"""
    value = server_env().get(name, "").strip().lower()
    if value == "":
        return default
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise RuntimeError(f"{name}={value!r} 不是服务能解析的布尔值")


def captcha_enabled():
    """服务是否开启验证码（YUDAO_CAPTCHA_ENABLE，默认开启）。"""
    return server_bool("YUDAO_CAPTCHA_ENABLE", True)


def reused_ticket_code():
    """同一张验证码票据第二次登录的业务码：开启验证码时票据已消费（1002000004）；关闭时登录不校验票据（0）。"""
    return 1002000004 if captcha_enabled() else 0


def request(method, path, headers=None, body=None, raw=False, base_url=None, data=None):
    """调用服务，断言 HTTP 200 与 JSON 内容类型；`raw` 为真时返回 (状态, 响应头, 字节)。

    `body` 按 JSON 发送；`data` 为原始字节（由调用方设置 Content-Type）。`base_url` 默认 E2E_BASE_URL。
    """
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request((base_url or env("E2E_BASE_URL")) + path, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=15) as response:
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


# 实体的 @KeySequence 不是「<表名>_seq」的表（同 nodejs/src/framework/db/columns.ts 的 SEQUENCE_OVERRIDES：Java 9be291b 的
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
    output = _docker(
        "exec", "-i", "-e", "MYSQL_PWD", env("E2E_DB_CONTAINER"), "mysql", "--protocol=TCP", "-h127.0.0.1",
        "-u" + env("E2E_DB_USER"), "--default-character-set=utf8mb4", "-N", "-B", env("E2E_DB_NAME"),
        input_bytes=sql.encode("utf-8"), extra_env={"MYSQL_PWD": env("E2E_DB_PASSWORD")},
    )
    return [line.split("\t") for line in output.splitlines()]


def run_monitor_sql(sql):
    """用本轮的监控账号执行 SQL：只有 PROCESS 与 performance_schema 锁表的只读权限，只给用例观察锁等待，服务不用它。"""
    output = _docker(
        "exec", "-i", "-e", "MYSQL_PWD", env("E2E_DB_CONTAINER"), "mysql", "--protocol=TCP", "-h127.0.0.1",
        "-u" + env("E2E_DB_MONITOR_USER"), "-N", "-B",
        input_bytes=sql.encode("utf-8"), extra_env={"MYSQL_PWD": env("E2E_DB_MONITOR_PASSWORD")},
    )
    return [line.split("\t") for line in output.splitlines()]


def lock_waiters(connection_id):
    """正在等待 connection_id 这个会话的事务所持锁的事务数（data_lock_waits 按阻塞方的事务编号关联 INNODB_TRX）。
    PostgreSQL 为 pg_blocking_pids 里含该会话的会话数（同一账号的会话都可见，不需要监控账号）。"""
    if is_postgres():
        return int(run_sql("SELECT COUNT(*) FROM pg_stat_activity "
                           f"WHERE {int(connection_id)} = ANY (pg_blocking_pids(pid));", rewrite=False)[0][0])
    return int(run_monitor_sql(
        "SELECT COUNT(*) FROM performance_schema.data_lock_waits w "
        "JOIN information_schema.INNODB_TRX t ON t.trx_id = w.BLOCKING_ENGINE_TRANSACTION_ID "
        f"WHERE t.trx_mysql_thread_id = {int(connection_id)};")[0][0])


# 后台事务持锁睡眠的上限与看守线程等待等待者的时限（run_sql 的 docker exec 超时为 60 秒）
_HOLD_SECONDS = 50
_WATCH_SECONDS = 40


class HeldLock:
    """后台持锁事务与看守线程（hold_transaction 返回）。看守线程用监控账号轮询，看到有事务在等后台会话持有的锁时记下；
    auto_release 时随即 KILL QUERY 打断后台会话的 DO SLEEP，后台事务执行余下语句并提交，否则等 join() 时再打断（用例要在
    被测请求等锁期间做别的事，如客户端断开）。不靠固定时长，也不看实例级计数器。时限内没有等待者也打断，join() 按失败
    报告：被测请求没有去拿后台事务持有的锁，用例未检验串行化，不真空通过。"""

    def __init__(self, thread, connection_id, auto_release=True, errors=None, gate=None):
        self.thread = thread
        self.gate = gate
        self.connection_id = connection_id
        self.auto_release = auto_release
        self.errors = errors if errors is not None else []
        self.waited = False
        self.released = False
        self.release_lock = threading.Lock()
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()

    def _watch(self):
        try:
            deadline = time.time() + _WATCH_SECONDS
            while time.time() < deadline and self.thread.is_alive():
                if lock_waiters(self.connection_id) > 0:
                    self.waited = True
                    break
                time.sleep(0.1)
            if self.auto_release or not self.waited:
                self._release()
        except Exception as error:  # noqa: BLE001 看守线程的失败交给 join() 报告（join 会再放行一次）
            self.errors.append(error)

    def _release(self):
        # 只打断一次：DO SLEEP 被打断后后台会话接着执行余下语句，再打断会中止 UPDATE/COMMIT（事务回滚），
        # 会话已结束时 KILL 报「Unknown thread id」
        with self.release_lock:
            if self.released:
                return
            self.released = True
            if self.gate is not None:
                # PostgreSQL：关闭持有闸门锁的会话，后台事务取到闸门后执行余下语句并提交
                self.gate.close()
                return
            if self.thread.is_alive():
                # 同一账号可以打断自己的会话；DO SLEEP 被打断时返回 1、语句不报错，事务照常继续
                try:
                    run_sql(f"KILL QUERY {int(self.connection_id)};")
                except RuntimeError as error:
                    # 判断与 KILL 之间后台会话恰好结束（ER_NO_SUCH_THREAD 1094）
                    if "1094" not in str(error):
                        raise

    def join(self):
        self.watcher.join()
        self._release()
        self.thread.join()
        if self.errors:
            raise AssertionError(f"后台事务执行失败（会话 {self.connection_id}）：{self.errors[0]}")
        if not self.waited:
            raise AssertionError(f"{_WATCH_SECONDS} 秒内没有事务等待后台事务（会话 {self.connection_id}）的锁，用例未检验串行化")


class _PgGate:
    """PostgreSQL 的放行闸门：另一个 psql 会话持有 advisory 锁 (0, key)，后台事务在原 DO SLEEP 处等这把锁；close() 结束该
    会话、锁随之释放。打断 pg_sleep 会让事务报错回滚（MySQL 打断 DO SLEEP 只是提前返回），所以不用 pg_cancel_backend。"""

    def __init__(self):
        self.key = lock_key("e2e-gate-" + secrets.token_hex(6))
        environment = {key: value for key, value in os.environ.items() if key not in _DOCKER_ENV_BLOCKLIST}
        environment["PGPASSWORD"] = env("E2E_DB_PASSWORD")
        self.process = subprocess.Popen(
            ["docker", "--context", env("E2E_DOCKER_CONTEXT"), "exec", "-i", "-e", "PGPASSWORD", env("E2E_DB_CONTAINER"),
             "psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", env("E2E_DB_USER"),
             "-d", env("E2E_DB_NAME")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment, text=True)
        self.process.stdin.write(f"SELECT pg_advisory_lock(0, {self.key}); SELECT 'gate-ready';\n")
        self.process.stdin.flush()
        for line in self.process.stdout:
            if line.strip() == "gate-ready":
                return
        raise AssertionError("闸门会话没有取到锁：" + self.process.stderr.read())

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def hold_transaction(sql, auto_release=True):
    """在后台会话执行事务 sql（恰含一处 `DO SLEEP(3);`，之前的语句已持有要测的行锁），返回 HeldLock。

    `DO SLEEP(3);` 换成「取用户级锁作标记、DO SLEEP(上限)」：轮询标记（IS_USED_LOCK 返回持有者的会话编号，不需要额外权限）
    确认行锁已经持有后返回；之后由 HeldLock 在被测请求等上锁时（auto_release）或 join() 时放行。"""
    assert sql.count("DO SLEEP(3);") == 1, sql
    marker = sql_string("e2e-hold-" + secrets.token_hex(6))
    gate = None
    if is_postgres():
        # 标记同样是会话级 advisory 锁（run_sql 把 DO GET_LOCK(名称, 0) 改写成 pg_try_advisory_lock，IS_USED_LOCK 查 pg_locks）；
        # 放行改为等闸门会话的锁（_PgGate），最多等 _HOLD_SECONDS 秒，超时时事务报错回滚（join() 报告）
        gate = _PgGate()
        sql = sql.replace("DO SLEEP(3);", f"DO GET_LOCK({marker}, 0); SET LOCAL lock_timeout = '{_HOLD_SECONDS}s'; "
                                          f"SELECT pg_advisory_lock(0, {gate.key}); SELECT pg_advisory_unlock(0, {gate.key});")
    else:
        sql = sql.replace("DO SLEEP(3);", f"DO GET_LOCK({marker}, 0); DO SLEEP({_HOLD_SECONDS});") + f" DO RELEASE_LOCK({marker});"
    errors = []

    def run():
        try:
            run_sql(sql)
        except Exception as error:  # noqa: BLE001 后台事务的失败交给 join() 报告
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.time() + 60
    while True:
        holder = run_sql(f"SELECT IS_USED_LOCK({marker});")[0][0]
        if holder != "NULL":
            return HeldLock(thread, int(holder), auto_release, errors, gate)
        if not thread.is_alive() or time.time() > deadline:
            if gate is not None:
                gate.close()
            raise AssertionError(f"后台事务没有拿到锁：{errors}")
        time.sleep(0.05)


class RowLock:
    """另一个会话加锁（默认锁住一行），直到 release：KILL 该会话（PostgreSQL 为 pg_terminate_backend），事务回滚、锁释放。

    lock_sql 成功后再取一把命名锁作为「已持锁」的信号，IS_USED_LOCK 同时给出该会话的连接编号（PostgreSQL 由 run_sql 改写成
    会话级 advisory 锁与 pg_locks 查询）；该会话持锁至多 50 秒（之后自行提交退出）。同 e2e/go 的 RowLock。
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
        except Exception:  # noqa: BLE001 release 时结束了该会话
            pass

    def release(self):
        """结束该会话（可重复调用），等它结束。会话已自行结束时 MySQL 的 KILL 报连接不存在，照样等线程结束；线程仍在时
        才抛出 KILL 的错误。"""
        if not self.released:
            self.released = True
            try:
                run_sql(f"KILL {self.connection};")
            except RuntimeError:
                self.thread.join(timeout=60)
                if self.thread.is_alive():
                    raise
        self.thread.join(timeout=60)


def wait_blocked_update(table, timeout=30, statement="UPDATE"):
    """等到另一个会话的语句阻塞在该表（另一个会话持有行锁、间隙锁、表锁）。

    statement 为语句开头：UPDATE、INSERT INTO（TypeORM 写法，表名带引号：MySQL 反引号、PostgreSQL 双引号）。PostgreSQL 只认
    正在等锁（wait_event_type 为 Lock）的会话；MySQL 的 PROCESSLIST 没有等锁标志，按语句仍在执行判断，调用方要保证此时
    确有会话持有冲突的锁（同 e2e/go）。
    """
    q = '"' if is_postgres() else "`"
    patterns = [f"{statement} {q}{table}{q}%", f"{statement} {table} %"]
    if is_postgres():
        like = " OR ".join(f"query LIKE '{pattern}'" for pattern in patterns)
        sql = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
               f"AND wait_event_type = 'Lock' AND ({like});")
    else:
        like = " OR ".join(f"INFO LIKE '{pattern}'" for pattern in patterns)
        sql = f"SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND ({like});"
    deadline = time.monotonic() + timeout
    while int(run_sql(sql, rewrite=False)[-1][0]) == 0:
        if time.monotonic() > deadline:
            raise AssertionError(f"没有观察到阻塞在 {table} 的 {statement}")
        time.sleep(0.05)


def wait_query_running(pattern, timeout=10):
    """轮询到有别的会话正在执行 LIKE pattern 的语句（MySQL 查 PROCESSLIST、PostgreSQL 查 pg_stat_activity；服务与 run_sql
    用同一个库用户，不需要额外权限）。"""
    if is_postgres():
        sql = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' "
               f"AND query LIKE {sql_string(pattern)};")
    else:
        sql = ("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
               f"AND COMMAND = 'Query' AND INFO LIKE {sql_string(pattern)};")
    deadline = time.time() + timeout
    while run_sql(sql, rewrite=False)[0][0] == "0":
        if time.time() > deadline:
            raise AssertionError(f"{timeout} 秒内没有会话执行 {pattern}")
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
    """Java JsonUtils 输出 Long：超出 JS 安全整数范围（±(2^53-1)）时为字符串，否则为数字。"""
    number = int(value)
    return number if -(2 ** 53 - 1) <= number <= 2 ** 53 - 1 else str(number)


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
