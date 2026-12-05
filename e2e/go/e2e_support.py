"""Go E2E 用例共用的辅助：HTTP 调用、本轮专用库 SQL、Redis 读取、AES-ECB 加密、现场创建的租户与管理员。

只通过 e2e/go/run.sh 导出的 E2E_* 环境变量访问本轮自建的容器与服务。当前只覆盖 MySQL；
共享的租户与登录断言之后由协调方抽到仓库根 e2e/。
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
        raise RuntimeError(f"缺少环境变量 {name}，请通过 e2e/go/run.sh 运行")
    return value


def server_env():
    """run.sh --server-env 传给服务的配置，形如 {'YUDAO_CAPTCHA_ENABLE': 'false'}。"""
    result = {}
    for entry in os.environ.get("E2E_SERVER_ENV", "").split():
        key, _, value = entry.partition("=")
        result[key] = value
    return result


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


def run_sql(sql):
    """在本轮专用库执行 SQL，返回以制表符分隔的结果行（NULL 输出为 NULL）。"""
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
    """MySQL 字符串字面量（默认把反斜杠当转义符）。"""
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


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


def create_admin(tenant_id, username, password):
    """在租户下现场创建超级管理员（角色编码 super_admin 拥有全部权限），返回用户编号。"""
    user_id = create_user(tenant_id, username, password)
    role_id = run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, "
                      f"tenant_id) VALUES ('e2e 超级管理员', 'super_admin', 0, 1, '', 0, 1, {tenant_id}); "
                      "SELECT LAST_INSERT_ID();")[-1][0]
    run_sql(f"INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES ({user_id}, {role_id}, {tenant_id});")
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
