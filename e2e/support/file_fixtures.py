"""文件内容、存储配置与主配置恢复。"""

import os
import secrets
import shutil
import tempfile
import threading
import time

from e2e_support import env, request, run_sql
from test_auth_login import bearer
from test_system_admin import api, error, ok, root_token, tag

SYSTEM_ERROR = error(500, "系统异常")
FILE_NOT_EXISTS = error(1_001_003_001, "文件不存在")
FILE_IS_EMPTY = error(1_001_003_002, "文件为空")
FILE_PATH_INVALID = error(1_001_003_003, "文件路径不正确")
FILE_TYPE_NOT_ALLOWED = error(1_001_003_004, "不支持的文件类型")
CONFIG_NOT_EXISTS = error(1_001_006_000, "文件配置不存在")
CONFIG_DELETE_MASTER = error(1_001_006_001, "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件")

CLASS_PREFIX = "cn.iocoder.yudao.module.infra.framework.file.core.client."
DB_CLASS = CLASS_PREFIX + "db.DBFileClientConfig"
LOCAL_CLASS = CLASS_PREFIX + "local.LocalFileClientConfig"

PNG = bytes.fromhex("89504e470d0a1a0a0000000d494844520000000100000001080200000090775"
                    "3de0000000049454e44ae426082")
TEXT = b"Hello world\nsecond line\n"
SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
       b'<rect width="10" height="10"/></svg>')
HTML = b"<!DOCTYPE html>\n<html><head><title>t</title></head><body>hi</body></html>"
ALL_BYTES = bytes(range(256))

_STATE = {}


def multipart(parts):
    """parts 为 (名称, 文件名或 None, 字节或字符串)；返回 (Content-Type, 字节)。"""
    boundary = "e2e" + secrets.token_hex(8)
    chunks = []
    for name, filename, value in parts:
        disposition = f'form-data; name="{name}"'
        if filename is not None:
            disposition += f'; filename="{filename}"'
        chunks.append(f"--{boundary}\r\nContent-Disposition: {disposition}\r\n\r\n".encode("utf-8"))
        chunks.append(value if isinstance(value, bytes) else value.encode("utf-8"))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return "multipart/form-data; boundary=" + boundary, b"".join(chunks)


def unique_dir():
    return "e2e/" + tag()


def upload(filename, content, directory=None, token=None, tenant_id=None):
    """上传；同一天同名文件的路径相同（与 Java 一致），用例默认用随机目录隔离。"""
    parts = [("file", filename, content)] if filename is not None else []
    if directory is not None:
        parts.append(("directory", None, directory))
    content_type, data = multipart(parts or [("other", None, "x")])
    headers = {**bearer(token or _STATE["token"], tenant_id), "Content-Type": content_type}
    return request("POST", "/admin-api/infra/file/upload", headers=headers, data=data)


def upload_disposition(params, content, directory):
    """file 部件 Content-Disposition 里 `form-data; name="file"` 之后的部分原样写出，用于文件名的解析规则。"""
    boundary = "e2e" + secrets.token_hex(8)
    data = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"{params}\r\n\r\n'.encode("utf-8") + content +
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="directory"\r\n\r\n{directory}\r\n'
            f'--{boundary}--\r\n'.encode("utf-8"))
    headers = {**bearer(_STATE["token"]), "Content-Type": "multipart/form-data; boundary=" + boundary}
    return request("POST", "/admin-api/infra/file/upload", headers=headers, data=data)


def download(path_or_url):
    """匿名、不带租户头下载；返回 (状态, 响应头, 字节)。"""
    base = env("E2E_BASE_URL")
    path = path_or_url[len(base):] if path_or_url.startswith(base) else path_or_url
    return request("GET", path, raw=True)


def config_call(method, endpoint, payload=None, **query):
    return api(method, "/infra/file-config" + endpoint, payload, query=query or None)


def file_call(method, endpoint, payload=None, **query):
    return api(method, "/infra/file" + endpoint, payload, query=query or None)


def master_ids():
    return [int(row[0]) for row in run_sql(
        "SELECT id FROM infra_file_config WHERE master = b'1' AND deleted = b'0' ORDER BY id;")]


def create_config(name, storage, config, remark=None):
    created = config_call("POST", "/create", {"name": name, "storage": storage, "config": config, "remark": remark})
    assert created["code"] == 0, created
    return created["data"]


def file_rows(url):
    """按 URL 查文件记录，返回 [(编号, 配置编号, 名称, 路径, 类型, 大小)]。"""
    return [(int(r[0]), int(r[1]), r[2], r[3], r[4], int(r[5])) for r in run_sql(
        "SELECT id, config_id, name, path, type, size FROM infra_file "
        f"WHERE url = '{url.replace(chr(39), chr(39) * 2)}' AND deleted = b'0' ORDER BY id;")]


def setup_files(endpoint="http://127.0.0.1:1", domain="http://127.0.0.1:1/e2e"):
    base = env("E2E_BASE_URL")
    _STATE["token"] = root_token()
    _STATE["original_master"] = master_ids()
    _STATE["base_path"] = tempfile.mkdtemp(prefix="yudao-e2e-file-", dir=env("E2E_LOCAL_FILE_HOST_DIR"))
    _STATE["server_path"] = os.path.join(env("E2E_LOCAL_FILE_SERVER_DIR"), os.path.basename(_STATE["base_path"]))
    if _STATE["server_path"] != _STATE["base_path"]:
        # FPM 与测试进程的用户、挂载路径不同。仅放开本次新建的临时子目录。
        os.chmod(_STATE["base_path"], 0o777)
    _STATE["db"] = create_config("e2e 数据库 " + tag(), 1, {"domain": base}, remark="e2e")
    _STATE["local"] = create_config("e2e 本地 " + tag(), 10, {"basePath": _STATE["server_path"], "domain": base})
    # 失败用例只用不可用的 S3 地址，不依赖初始化脚本里的配置。
    _STATE["s3"] = create_config("e2e S3 " + tag(), 20, {
        "endpoint": endpoint, "domain": domain, "bucket": "e2e",
        "accessKey": "e2e-placeholder", "accessSecret": "e2e-placeholder", "enablePathStyleAccess": True,
        "enablePublicAccess": False})
    assert config_call("PUT", "/update-master", id=_STATE["db"]) == ok(True)


def tearDownModule():
    for master in _STATE.get("original_master", [])[:1]:
        config_call("PUT", "/update-master", id=master)
    shutil.rmtree(_STATE.get("base_path", ""), ignore_errors=True)


def use_master(config_id):
    assert config_call("PUT", "/update-master", id=config_id) == ok(True)


def hold_sql(sql):
    """在后台 MySQL 会话执行（含 DO SLEEP 的）事务，等它拿到锁后返回线程。

    在第一个 DO SLEEP 之前取一把命名锁作为「已持锁」的信号（IS_USED_LOCK 不需要额外权限），
    机器繁忙时 docker exec 启动慢，固定等待不够。
    """
    name = "e2e_hold_" + secrets.token_hex(6)
    assert "DO SLEEP(" in sql
    sql = sql.replace("DO SLEEP(", f"DO GET_LOCK('{name}', 0); DO SLEEP(", 1)
    thread = threading.Thread(target=run_sql, args=(sql,))
    thread.start()
    deadline = time.monotonic() + 30
    while run_sql(f"SELECT IS_USED_LOCK('{name}') IS NOT NULL;") != [["1"]]:
        if time.monotonic() > deadline or not thread.is_alive():
            raise AssertionError("后台会话没有拿到锁")
        time.sleep(0.05)
    return thread
