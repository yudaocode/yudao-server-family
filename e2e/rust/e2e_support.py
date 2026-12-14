"""E2E 用例共用的辅助：HTTP 调用、本轮专用库 SQL、Redis 读取、AES-ECB 加密、现场创建的租户与管理员。

只通过 run.sh 导出的 E2E_* 环境变量访问本轮自建的容器与服务。库为 MySQL 或 PostgreSQL（E2E_DB_KIND）：
用例按 MySQL 写 SQL，PostgreSQL 下由 run_sql 改写（反引号、b'0'、CAST AS SIGNED、LAST_INSERT_ID，以及
没写主键的 INSERT 按 `<表名>_seq` 补主键）；差异较大的语句由用例按 is_postgres() 分别给出。
"""

import json
import os
import secrets
import subprocess
import urllib.error
import urllib.request

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DOCKER_ENV_BLOCKLIST = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")


def env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"缺少环境变量 {name}，请通过 e2e/rust/run.sh 运行")
    return value


def server_env():
    """run.sh --server-env 传给服务的配置，形如 {'YUDAO_CAPTCHA_ENABLE': 'false'}。"""
    result = {}
    for entry in os.environ.get("E2E_SERVER_ENV", "").split():
        key, _, value = entry.partition("=")
        result[key] = value
    return result


def request(method, path, headers=None, body=None, raw=False, base_url=None):
    """调用服务，断言 HTTP 200；`raw` 为真时返回 (状态, 响应头, 字节)。`base_url` 默认 E2E_BASE_URL。

    `body` 为 bytes 时按原样作为 JSON 请求体发送（保留数字原文、重复的键），否则用 `json.dumps` 序列化。
    """
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = bytes(body) if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode("utf-8")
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
    return env("E2E_DB_KIND") == "postgresql"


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


def _rewrite_tokens(statement):
    """字符串外：反引号换双引号，b'0' / b'1' 换成整数。"""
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
            out.append(statement[index + 2])
            index += 3
        elif char == "'":
            in_string = True
            out.append(char)
        elif char == "`":
            out.append('"')
        else:
            out.append(char)
        index += 1
    return "".join(out).replace(" AS SIGNED)", " AS BIGINT)").replace("LAST_INSERT_ID()", "lastval()")


# Java `@KeySequence` 与表名不一致的表（同 rust/framework/src/db/insert.rs）：刷新令牌与访问令牌共用一个序列
_SEQUENCE_OVERRIDES = {"system_oauth2_refresh_token": "system_oauth2_access_token_seq"}


def _add_sequence_id(statement):
    """`INSERT INTO t (cols) VALUES (..), (..)` 且 cols 不含 id 时，按应用取的序列（默认 `<表名>_seq`）补主键。"""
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
    sequence = _SEQUENCE_OVERRIDES.get(table, f"{table}_seq")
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
                out.append(f"nextval('{sequence}'), ")
            depth += 1
        elif char == ")":
            depth -= 1
    return f"{statement[:open_at].rstrip()} (id, {columns}) VALUES{''.join(out)}"


def postgres_sql(sql):
    """按 MySQL 写的测试 SQL 改写成 PostgreSQL 可执行的语句。"""
    return ";\n".join(_add_sequence_id(_rewrite_tokens(statement)) for statement in _split_statements(sql)) + ";"


def run_sql(sql):
    """在本轮专用库执行 SQL，返回以制表符分隔的结果行（NULL 输出为 NULL）。"""
    if is_postgres():
        output = _docker(
            "exec", "-i", "-e", "PGPASSWORD", env("E2E_DB_CONTAINER"), "psql", "-X", "-q", "-A", "-t",
            "-F", "\t", "-P", "null=NULL", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
            "-U", env("E2E_DB_USER"), "-d", env("E2E_DB_NAME"),
            input_bytes=postgres_sql(sql).encode("utf-8"), extra_env={"PGPASSWORD": env("E2E_DB_PASSWORD")},
        )
    else:
        output = _docker(
            "exec", "-i", "-e", "MYSQL_PWD", env("E2E_DB_CONTAINER"), "mysql", "--protocol=TCP", "-h127.0.0.1",
            "-u" + env("E2E_DB_USER"), "--default-character-set=utf8mb4", "-N", "-B", env("E2E_DB_NAME"),
            input_bytes=sql.encode("utf-8"), extra_env={"MYSQL_PWD": env("E2E_DB_PASSWORD")},
        )
    return [line.split("\t") for line in output.splitlines()]


def redis_get(key):
    """读取本轮专用 Redis 的字符串值，不存在时为 None。"""
    output = _docker(
        "exec", "-e", "REDISCLI_AUTH", env("E2E_REDIS_CONTAINER"), "redis-cli", "--raw", "GET", key,
        extra_env={"REDISCLI_AUTH": env("E2E_REDIS_PASSWORD")},
    )
    value = output.rstrip("\n")
    return value or None


def aes_encrypt(plain, key):
    """前端 aesEncrypt：AES-128-ECB + PKCS7，标准 Base64（用本机 openssl，不引第三方库）。"""
    result = subprocess.run(
        ["openssl", "enc", "-aes-128-ecb", "-K", key.encode("ascii").hex(), "-base64", "-A"],
        input=plain.encode("utf-8"), capture_output=True, check=True, timeout=30,
    )
    return result.stdout.decode("ascii").strip()


def sql_string(value):
    """字符串字面量：MySQL 默认把反斜杠当转义符，PostgreSQL（standard_conforming_strings）不当。"""
    if not is_postgres():
        value = value.replace("\\", "\\\\")
    return "'" + value.replace("'", "''") + "'"


def bcrypt_hash(password):
    """BCrypt 哈希（强度 10），用本机 htpasswd 生成；$2y$ 与 Spring 的 $2a$ 算法相同，统一写成 $2a$。"""
    result = subprocess.run(["htpasswd", "-nbBC", "10", "e2e", password], capture_output=True, check=True, timeout=30)
    return "$2a$" + result.stdout.decode("ascii").strip().split(":", 1)[1][4:]


def create_tenant(name, status=0, expire="2099-01-01 00:00:00", website=""):
    """现场创建租户（套餐 0 即系统租户），返回编号字符串。"""
    run_sql("INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) "
            f"VALUES ({sql_string(name)}, 'e2e', {status}, {sql_string(website)}, 0, '{expire}', 100);")
    return run_sql(f"SELECT id FROM system_tenant WHERE name = {sql_string(name)};")[0][0]


def create_admin(tenant_id, username, password):
    """在租户下现场创建超级管理员（角色编码 super_admin 拥有全部权限），返回用户编号字符串。"""
    run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
            f"({sql_string(username)}, {sql_string(bcrypt_hash(password))}, {sql_string(username)}, 0, {tenant_id});")
    user_id = run_sql(f"SELECT id FROM system_users WHERE username = {sql_string(username)} AND tenant_id = {tenant_id};")[0][0]
    run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) "
            f"VALUES ('e2e 超级管理员', 'super_admin', 0, 1, '', 0, 1, {tenant_id});")
    role_id = run_sql(f"SELECT MAX(id) FROM system_role WHERE tenant_id = {tenant_id} AND code = 'super_admin';")[0][0]
    run_sql(f"INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES ({user_id}, {role_id}, {tenant_id});")
    return int(user_id)


_ROOT = None


def root_admin():
    """本进程的根管理员：现场创建的系统租户与超级管理员，各用例不依赖种子账号。"""
    global _ROOT
    if _ROOT is None:
        suffix = secrets.token_hex(4)
        tenant_id = create_tenant("e2e-root-" + suffix)
        username, password = "e2eroot" + suffix, "Pw-" + secrets.token_hex(6)
        user_id = create_admin(tenant_id, username, password)
        _ROOT = {"tenant_id": tenant_id, "username": username, "password": password, "user_id": user_id}
    return _ROOT
