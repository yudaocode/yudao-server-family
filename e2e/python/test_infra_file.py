"""Infra 文件配置与文件的 HTTP E2E（主实例，断言沿用 e2e/go/test_infra_file.py，同一 Java 基线；与 Go 不同处在用例里
标注 python/AGENTS.md 第 13 节），只验收数据库（DB）与本地磁盘（LOCAL）两种存储：配置的增删改查、
`@class` 序列化、主配置切换与删除保护、存储配置校验、测试上传；文件上传的类型白名单、按摘要命名与补扩展名、
目录校验、下载的响应头（inline / attachment / CSP sandbox / nosniff）、404 空响应体、路径校验、`+` 字面保留、
前端直传登记（类型一致、去掉 URL 查询串）、查询与删除（同时删除存储里的内容），以及两张表忽略租户。
S3 / FTP / SFTP 只有配置的增删改查，文件读写在首版按系统异常返回，这里只断言这一点，不作为这些存储的验收。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- FileConfigController、FileConfigServiceImpl（创建 master=false；updateFileConfigMaster 先全部置否再置是；
  删除与批量删除拒绝主配置；testFileConfig 上传 public/{uuid}.jpg；getMasterFileClient 为 selectOne）
- FileClientConfig 各实现的校验文案（DBFileClientConfig、LocalFileClientConfig、S3FileClientConfig）
- FileController（upload 只需登录；`/{configId}/get/**` 免登录、忽略租户，文件不存在 HTTP 404）
- FileServiceImpl（validateFileName、validateContentType、appendExtension、generateUploadPath、createFile 登记时
  name 与 path 的类型须一致、removeUrlQuery；deleteFile 先删存储再删记录）、FileTypeUtils#writeAttachment
- 类型识别与下载响应头的期望值取自 Java 探针（python/tests/infra/file/testdata/upload_probe.tsv.gz 的同类样本）
- Infra SecurityConfiguration 按路径放行 `/admin-api/infra/file/*/get/**`（不限方法）
- FileConfigDO、FileDO 标注 @TenantIgnore；infra ErrorCodeConstants 的业务码与文案
"""

import hashlib
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse

from e2e_support import create_tenant, env, is_postgres, json_long, request, run_sql
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, root_token, tag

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


def setUpModule():
    base = env("E2E_BASE_URL")
    _STATE["token"] = root_token()
    _STATE["original_master"] = master_ids()
    _STATE["base_path"] = tempfile.mkdtemp(prefix="yudao-python-e2e-file-")
    _STATE["db"] = create_config("e2e 数据库 " + tag(), 1, {"domain": base}, remark="e2e")
    _STATE["local"] = create_config("e2e 本地 " + tag(), 10, {"basePath": _STATE["base_path"], "domain": base})
    # S3 只用来断言首版读写按系统异常：自建配置，不依赖初始化脚本里的示例编号；地址与密钥都是占位值，不会被连接
    _STATE["s3"] = create_config("e2e S3 " + tag(), 20, {
        "endpoint": "http://s3.example.invalid", "domain": "http://s3.example.invalid", "bucket": "e2e",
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


class FileConfigTest(unittest.TestCase):
    maxDiff = None

    def test_get_serializes_class_and_fields_in_order(self):
        base = env("E2E_BASE_URL")
        got = config_call("GET", "/get", id=_STATE["db"])["data"]
        self.assertEqual({k: v for k, v in got.items() if k not in ("createTime", "name")}, {
            "id": _STATE["db"], "storage": 1, "master": True, "remark": "e2e",
            "config": {"@class": DB_CLASS, "domain": base}})
        self.assertIsInstance(got["createTime"], int)
        local = config_call("GET", "/get", id=_STATE["local"])["data"]["config"]
        self.assertEqual(list(local.items()),
                         [("@class", LOCAL_CLASS), ("basePath", _STATE["base_path"]), ("domain", base)])
        # 库里直接存的 JSON 原样按 @class 解析；不存在返回 null
        self.assertEqual(config_call("GET", "/get", id=999_999_999), ok(None))

    def test_validation(self):
        self.assertEqual(config_call("POST", "/create", {"storage": 1, "config": {"domain": "http://a"}}),
                         invalid("配置名不能为空"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "config": {"domain": "http://a"}}),
                         invalid("存储器不能为空"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 1}), invalid("存储配置不能为空"))
        # Map<String, Object> 收到空白字符串：Jackson 空串强制转换失败（InvalidFormatException，原值为空串）
        for blank in ("", "  "):
            self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 1, "config": blank}),
                             error(400, "请求参数类型错误:"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 1, "config": "x"}),
                         error(400, "请求参数类型错误:config"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 1, "config": {}}),
                         invalid("domain 不能为空"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 1, "config": {"domain": "a b"}}),
                         invalid("domain 必须是 URL 格式"))
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 10,
                                                         "config": {"domain": "http://a"}}),
                         invalid("基础路径不能为空"))
        # 未知存储器：FileStorageEnum#getByStorage 为 null 后空指针
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 99, "config": {"domain": "http://a"}}),
                         SYSTEM_ERROR)
        self.assertEqual(config_call("PUT", "/update", {"id": 999_999_999, "name": "x", "storage": 1,
                                                        "config": {"domain": "http://a"}}), CONFIG_NOT_EXISTS)

    def test_update_page_and_delete(self):
        name = "e2e 配置 " + tag()
        config_id = create_config(name, 1, {"domain": "http://a.example", "ignored": 1}, remark="r1")
        got = config_call("GET", "/get", id=config_id)["data"]
        self.assertEqual((got["master"], got["remark"], got["config"]),
                         (False, "r1", {"@class": DB_CLASS, "domain": "http://a.example"}))
        # remark 为 null 不写
        self.assertEqual(config_call("PUT", "/update", {"id": config_id, "name": name + "改", "storage": 1,
                                                        "config": {"domain": "http://b.example"}}), ok(True))
        got = config_call("GET", "/get", id=config_id)["data"]
        self.assertEqual((got["name"], got["remark"], got["config"]["domain"]), (name + "改", "r1", "http://b.example"))

        page = config_call("GET", "/page", pageNo=1, pageSize=10, name=name, storage=1)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [config_id]))
        self.assertEqual(config_call("GET", "/page", pageNo=1, pageSize=10, name=name, storage=10)["data"],
                         {"list": [], "total": 0})

        self.assertEqual(config_call("DELETE", "/delete", id=_STATE["db"]), CONFIG_DELETE_MASTER)
        self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{config_id},{_STATE['db']}"),
                         CONFIG_DELETE_MASTER)
        self.assertEqual(config_call("GET", "/get", id=config_id)["data"]["id"], config_id)
        self.assertEqual(config_call("DELETE", "/delete", id=config_id), ok(True))
        self.assertEqual(config_call("DELETE", "/delete", id=config_id), CONFIG_NOT_EXISTS)
        other = create_config(name + "2", 1, {"domain": "http://a.example"})
        self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{other},999999999"), ok(True))
        self.assertEqual(config_call("GET", "/get", id=other), ok(None))
        self.assertEqual(config_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)

    def test_create_with_explicit_id(self):
        # FileConfigConvert 同名映射 id：照用请求里的编号，主键冲突按系统异常
        explicit = int(run_sql("SELECT COALESCE(MAX(id), 0) FROM infra_file_config;")[-1][0]) + 1000 + int(tag(), 16) % 1000
        payload = {"name": "e2e 指定编号 " + tag(), "storage": 1, "config": {"domain": "http://a.example"}, "id": explicit}
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功
            first = config_call("POST", "/create", payload)["data"]
            self.assertNotEqual(first, explicit)
            self.assertEqual(config_call("GET", "/get", id=first)["data"]["name"], payload["name"])
            self.assertGreater(config_call("POST", "/create", payload)["data"], first)
            return
        self.assertEqual(config_call("POST", "/create", payload), ok(explicit))
        self.assertEqual(config_call("GET", "/get", id=explicit)["data"]["name"], payload["name"])
        self.assertEqual(config_call("POST", "/create", payload), SYSTEM_ERROR)

    def test_update_master_is_exclusive(self):
        try:
            self.assertEqual(config_call("PUT", "/update-master", id=999_999_999), CONFIG_NOT_EXISTS)
            use_master(_STATE["local"])
            self.assertEqual(master_ids(), [_STATE["local"]])
            self.assertEqual(config_call("GET", "/get", id=_STATE["db"])["data"]["master"], False)
            # 主配置不唯一时（直接写库），上传按 selectOne 多行报系统异常
            run_sql(f"UPDATE infra_file_config SET master = b'1' WHERE id = {_STATE['db']};")
            self.assertEqual(upload("a.txt", TEXT), SYSTEM_ERROR)
        finally:
            use_master(_STATE["db"])
        self.assertEqual(master_ids(), [_STATE["db"]])

    # 收紧（python/AGENTS.md 第 13 节，与 Go 相同）：切换与删除在同一组行锁内判断目标与主标记，始终恰好一条主配置。
    # 另一个 MySQL 会话在事务里持锁数秒，模拟正在进行的删除或切换。

    def test_master_switch_waits_for_concurrent_delete(self):
        # 删除目标的事务先持锁：切换等它提交后发现目标已删，整体回滚，原主配置不变（Java 会清掉所有主标记）
        try:
            target = create_config("e2e 并发主配置 " + tag(), 1, {"domain": "http://a.example"})
            thread = hold_sql(f"BEGIN; SELECT id FROM infra_file_config WHERE id = {target} FOR UPDATE; DO SLEEP(3); "
                              f"UPDATE infra_file_config SET deleted = b'1' WHERE id = {target}; COMMIT;")
            out = config_call("PUT", "/update-master", id=target)
            thread.join()
            self.assertEqual(out, CONFIG_NOT_EXISTS)
            self.assertEqual(master_ids(), [_STATE["db"]])
        finally:
            use_master(_STATE["db"])

    def test_master_delete_waits_for_concurrent_switch(self):
        # 切换主配置的事务先持锁：单删、批删等它提交后看到目标已是主配置，拒绝删除（Java 会删掉主配置）
        try:
            for endpoint, query in (("/delete", "id"), ("/delete-list", "ids")):
                with self.subTest(endpoint=endpoint):
                    target = create_config("e2e 并发主配置 " + tag(), 1, {"domain": "http://a.example"})
                    thread = hold_sql("BEGIN; SELECT id FROM infra_file_config WHERE deleted = b'0' FOR UPDATE; DO SLEEP(3); "
                                      "UPDATE infra_file_config SET master = b'0' WHERE deleted = b'0'; "
                                      f"UPDATE infra_file_config SET master = b'1' WHERE id = {target}; COMMIT;")
                    out = config_call("DELETE", endpoint, **{query: target})
                    thread.join()
                    self.assertEqual(out, CONFIG_DELETE_MASTER)
                    self.assertEqual(master_ids(), [target])
                    use_master(_STATE["db"])
        finally:
            use_master(_STATE["db"])
        self.assertEqual(master_ids(), [_STATE["db"]])

    def test_test_upload(self):
        base = env("E2E_BASE_URL")
        for config_id in (_STATE["db"], _STATE["local"]):
            url = config_call("GET", "/test", id=config_id)["data"]
            prefix = f"{base}/admin-api/infra/file/{config_id}/get/public/"
            self.assertRegex(url, "^" + re.escape(prefix) + "[0-9a-f]{32}\\.jpg$")
            status, headers, content = download(url)
            self.assertEqual((status, headers["Content-Type"], content[:2]), (200, "image/jpeg", b"\xff\xd8"))
            filename = url[len(prefix):]
            self.assertEqual(headers["Content-Disposition"],
                             f"inline;filename=\"{filename}\";filename*=UTF-8''{filename}")
        self.assertTrue(os.listdir(os.path.join(_STATE["base_path"], "public")))
        # S3 首版没有客户端：测试上传按系统异常
        self.assertEqual(config_call("GET", "/test", id=_STATE["s3"]), SYSTEM_ERROR)
        self.assertEqual(config_call("GET", "/test", id=999_999_999), CONFIG_NOT_EXISTS)

    def test_permission_and_tenant_ignore(self):
        tenant_id = create_tenant("e2e 文件租户 " + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:file-config:query"])
        token = login_token(tenant_id, username, password)
        got = api("GET", "/infra/file-config/get", token=token, tenant_id=tenant_id, query={"id": _STATE["db"]})
        self.assertEqual(got["data"]["id"], _STATE["db"])
        self.assertEqual(api("DELETE", "/infra/file-config/delete", token=token, tenant_id=tenant_id,
                             query={"id": _STATE["db"]}), FORBIDDEN)
        self.assertEqual(request("GET", f"/admin-api/infra/file-config/get?id={_STATE['db']}"), UNAUTHORIZED)


class FileUploadTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        use_master(_STATE["db"])

    def assert_upload(self, filename, content, stored_name, directory=None, disposition=None):
        base = env("E2E_BASE_URL")
        directory = directory or unique_dir()
        if disposition is None:
            result = upload(filename, content, directory)
        else:
            result = upload_disposition(disposition, content, directory)
        self.assertEqual(result["code"], 0, result)
        url = result["data"]
        prefix = f"{base}/admin-api/infra/file/{_STATE['db']}/get/{directory}/"
        encoded = urllib.parse.quote(stored_name, safe="+")
        self.assertRegex(url, "^" + re.escape(prefix) + r"\d{8}/" + re.escape(encoded) + "$")
        rows = file_rows(url)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual((rows[0][1], rows[0][2], rows[0][5]), (_STATE["db"], stored_name, len(content)))
        self.assertEqual(rows[0][3], url[len(f"{base}/admin-api/infra/file/{_STATE['db']}/get/"):]
                         .replace(encoded, stored_name))
        return url, rows[0]

    def assert_download(self, url, content, content_type, disposition, sandbox=False):
        status, headers, body = download(url)
        self.assertEqual((status, body), (200, content))
        self.assertEqual((headers["Content-Type"], headers["Content-Disposition"], headers["X-Content-Type-Options"],
                          headers.get("Content-Security-Policy")),
                         (content_type, disposition, "nosniff", "sandbox" if sandbox else None))

    def test_image_inline_and_directory(self):
        directory = unique_dir()
        url, row = self.assert_upload("a.png", PNG, "a.png", directory)
        self.assertEqual(row[4], "image/png")
        self.assert_download(url, PNG, "image/png", "inline;filename=\"a.png\";filename*=UTF-8''a.png")
        page = file_call("GET", "/page", pageNo=1, pageSize=10, path=directory, type="png")["data"]
        # MySQL 种子的文件自增编号超出 JS 安全整数范围，按 Java JsonUtils 输出为字符串；PostgreSQL 序列值在范围内为数字
        self.assertEqual([item["id"] for item in page["list"]], [json_long(row[0])])
        got = file_call("GET", "/get", id=row[0])["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {
            "id": json_long(row[0]), "configId": _STATE["db"], "path": row[3], "name": "a.png", "url": url,
            "type": "image/png", "size": len(PNG)})

    def test_type_detection_and_naming(self):
        # 无扩展名按识别结果补扩展名；文件名为空按内容 SHA-256 命名
        self.assert_upload("a", PNG, "a.png")
        self.assert_upload("", TEXT, hashlib.sha256(TEXT).hexdigest() + ".txt")
        # 内容是 PNG、名为 a.txt：类型取 image/png，下载按图片 inline
        url, row = self.assert_upload("a.txt", PNG, "a.txt")
        self.assertEqual(row[4], "image/png")
        self.assert_download(url, PNG, "image/png", "inline;filename=\"a.txt\";filename*=UTF-8''a.txt")
        # 中文文件名：退化文件名逐字符换成 _，filename* 按 UTF-8 编码
        url, _ = self.assert_upload("中文.png", PNG, "中文.png")
        self.assert_download(url, PNG, "image/png",
                             "inline;filename=\"__.png\";filename*=UTF-8''%E4%B8%AD%E6%96%87.png")
        # `+` 在 URL 路径里保持字面，下载时也不当作空格
        url, _ = self.assert_upload("a+b.txt", TEXT, "a+b.txt")
        self.assertIn("/a+b.txt", url)
        self.assert_download(url, TEXT, "text/plain", "attachment;filename=\"a+b.txt\";filename*=UTF-8''a+b.txt")
        # .bin 允许任意二进制
        self.assert_upload("a.bin", ALL_BYTES, "a.bin")

    def test_filename_follows_spring_content_disposition(self):
        # MultipartFile 的分类与原始文件名按 Spring ContentDisposition#parse（StandardMultipartHttpServletRequest）：
        # filename* 优先于 filename，参数名不分大小写，filename 里的 RFC 2047 编码字解码，`filename =` 不算文件名
        self.assert_upload(None, PNG, "中.png", disposition="; filename=\"b.png\"; filename*=UTF-8''%E4%B8%AD.png")
        self.assert_upload(None, PNG, "a.png", disposition='; FILENAME="a.png"')
        self.assert_upload(None, PNG, "中文.png", disposition='; filename="=?UTF-8?B?5Lit5paHLnBuZw==?="')
        self.assertEqual(upload_disposition('; filename ="a.png"', PNG, unique_dir()), invalid("文件附件不能为空"))

    def test_head_download_uses_get_handler_and_path_permit(self):
        # Spring 的 GET 映射也接受 HEAD：响应头与 GET 相同、没有响应体。下载路径另由 Infra SecurityConfiguration 按路径
        # /admin-api/infra/file/*/get/** 放行、不限方法，匿名 HEAD 同样免登录；其它 GET 接口的 HEAD 仍要登录
        url, _ = self.assert_upload("a.png", PNG, "a.png")
        path = url[len(env("E2E_BASE_URL")):]
        _, get_headers, _ = download(url)
        names = ["Content-Type", "Content-Disposition", "X-Content-Type-Options"]
        for headers_in in (bearer(_STATE["token"]), {}):
            status, headers, body = request("HEAD", path, headers=headers_in, raw=True)
            self.assertEqual((status, body), (200, b""))
            self.assertEqual([headers[name] for name in names], [get_headers[name] for name in names])
        status, headers, body = request("HEAD", "/admin-api/infra/file/page?pageNo=1&pageSize=1", raw=True)
        self.assertEqual((status, body, headers.get("Content-Disposition")), (200, b"", None))
        self.assertTrue(headers["Content-Type"].startswith("application/json"), headers["Content-Type"])
        # 按路径放行不限方法（与 Java 相同，Go 只放行 GET、HEAD）：匿名 POST 不要求登录，下载路径没有 POST 处理器，
        # 返回 405；其它路径的匿名 POST 仍是 401
        method_error = error(405, "请求方法不正确:Request method 'POST' is not supported")
        self.assertEqual(request("POST", path), method_error)
        self.assertEqual(request("POST", path, headers=bearer(_STATE["token"])), method_error)
        self.assertEqual(request("POST", "/admin-api/infra/file/page"), UNAUTHORIZED)

    def test_download_without_path(self):
        # `/{configId}/get` 也匹配 `/get/**`（与 Java 相同），路径为空：Assert.notEmpty 抛出，按系统异常；匿名可访问
        for suffix in ("get", "get/"):
            self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['db']}/{suffix}"), SYSTEM_ERROR)

    def test_same_path_serves_latest_content(self):
        # 同一天同目录同名：路径相同，记录各一条，下载取存储里最新的内容、文件名取最新的记录
        directory = unique_dir()
        first = upload("a.txt", TEXT, directory)["data"]
        second = upload("a.txt", HTML, directory)["data"]
        self.assertEqual(first, second)
        self.assertEqual([row[4] for row in file_rows(first)], ["text/plain", "text/html"])
        self.assertEqual(download(first)[2], HTML)

    def test_scriptable_types_are_sandboxed(self):
        url, _ = self.assert_upload("a.svg", SVG, "a.svg")
        self.assert_download(url, SVG, "image/svg+xml", "attachment;filename=\"a.svg\";filename*=UTF-8''a.svg",
                             sandbox=True)
        url, row = self.assert_upload("a.txt", HTML, "a.txt")
        self.assertEqual(row[4], "text/html")
        self.assert_download(url, HTML, "text/html", "attachment;filename=\"a.txt\";filename*=UTF-8''a.txt",
                             sandbox=True)

    def test_rejections(self):
        self.assertEqual(upload("a.png", TEXT), FILE_TYPE_NOT_ALLOWED)  # 图片扩展名须与内容一致
        self.assertEqual(upload("a.exe", ALL_BYTES), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(upload("a", ALL_BYTES), FILE_TYPE_NOT_ALLOWED)  # 无扩展名的 octet-stream
        self.assertEqual(upload("a.svg", HTML), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(upload("a.txt", b""), FILE_IS_EMPTY)
        self.assertEqual(upload(None, b""), invalid("文件附件不能为空"))
        self.assertEqual(upload("a.txt", TEXT, directory="../x"), invalid("文件目录不正确"))
        self.assertEqual(upload("a.txt", TEXT, directory="/x"), invalid("文件目录不正确"))
        self.assertEqual(request("POST", "/admin-api/infra/file/upload"), UNAUTHORIZED)

    def test_db_record_failure_leaves_no_content(self):
        # 文件名超出 infra_file.name 的 varchar(256)：登记失败按系统异常。DB 存储器的内容与记录在同一事务里回滚，
        # 不留内容行（Java 分两次提交，内容行留在库里）
        directory = unique_dir()
        self.assertEqual(upload("a" * 300 + ".txt", TEXT, directory), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_file_content WHERE path LIKE '{directory}/%';")[-1][0], "0")

    def test_download_errors(self):
        db = _STATE["db"]
        status, _, body = download(f"/admin-api/infra/file/{db}/get/e2e/none-{tag()}.png")
        self.assertEqual((status, body), (404, b""))
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get/C:/x.png"), FILE_PATH_INVALID)
        self.assertEqual(request("GET", f"/admin-api/infra/file/999999999/get/a.png"), SYSTEM_ERROR)
        # S3 首版没有客户端：读取按系统异常
        self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['s3']}/get/a.png"), SYSTEM_ERROR)

    def test_presigned_url_not_supported(self):
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png"), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/presigned-url"), error(400, "请求参数缺失:name"))
        self.assertEqual(file_call("GET", "/presigned-url", name="a.exe"), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png", directory="../x"), FILE_PATH_INVALID)


class FileRecordTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        use_master(_STATE["db"])

    def record(self, **overrides):
        body = {"configId": _STATE["db"], "path": f"e2e/rec-{tag()}/a.png", "name": "a.png",
                "url": "http://cdn.example/x/a.png", "type": "text/plain", "size": 3, **overrides}
        return file_call("POST", "/create", body)

    def test_create_record(self):
        created = self.record(url="http://user:pw@cdn.example/x/中文.png?sig=1#frag")
        self.assertEqual(created["code"], 0, created)
        got = file_call("GET", "/get", id=created["data"])["data"]
        # 类型按文件名识别（覆盖请求里的 type）；URL 去掉用户信息、查询串与锚点，路径重新编码
        self.assertEqual((got["type"], got["url"], got["size"]),
                         ("image/png", "http://cdn.example/x/%E4%B8%AD%E6%96%87.png", 3))
        self.assertEqual(self.record(path="e2e/a.txt"), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(self.record(name="a.exe", path="e2e/a.exe"), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(self.record(path="../a.png"), FILE_PATH_INVALID)
        self.assertEqual(self.record(name="x/a.png"), FILE_PATH_INVALID)
        self.assertEqual(self.record(configId=None), invalid("文件配置编号不能为空"))
        self.assertEqual(self.record(url=None), invalid("文件 URL不能为空"))
        self.assertEqual(file_call("GET", "/get", id=999_999_999), FILE_NOT_EXISTS)

    def test_delete_removes_content(self):
        url = upload("a.txt", TEXT, unique_dir())["data"]
        file_id = file_rows(url)[0][0]
        self.assertEqual(download(url)[0], 200)
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), ok(True))
        self.assertEqual(download(url)[:3:2], (404, b""))
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), FILE_NOT_EXISTS)

        first, second = upload("a.txt", TEXT, unique_dir())["data"], upload("b.txt", TEXT, unique_dir())["data"]
        ids = [file_rows(first)[0][0], file_rows(second)[0][0]]
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{ids[0]},{ids[1]},999999999"), ok(True))
        self.assertEqual((download(first)[0], download(second)[0]), (404, 404))
        self.assertEqual(file_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)

        # 配置是 S3 的记录：删除时取不到客户端，按系统异常，记录保留
        s3_record = self.record(configId=_STATE["s3"])["data"]
        self.assertEqual(file_call("DELETE", "/delete", id=s3_record), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/get", id=s3_record)["data"]["id"], s3_record)

    def test_deleted_config_fails_immediately(self):
        # 经管理端正常流程删除用过的非主配置：每次查库建客户端（与 Go 相同），该配置下文件的下载与删除立即按系统异常，
        # 记录保留。Java 的客户端工厂不移除已建的实例，本进程用过的配置删除后仍能下载、删除，直到重启
        # （python/AGENTS.md 第 13 节）
        config = create_config("e2e 待删 " + tag(), 1, {"domain": env("E2E_BASE_URL")})
        use_master(config)
        try:
            url = upload("a.txt", TEXT, unique_dir())["data"]
        finally:
            use_master(_STATE["db"])
        self.assertEqual(download(url)[:3:2], (200, TEXT))
        row = file_rows(url)[0]
        self.assertEqual(config_call("DELETE", "/delete", id=config), ok(True))
        self.assertEqual(request("GET", url[len(env("E2E_BASE_URL")):]), SYSTEM_ERROR)
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), SYSTEM_ERROR)
        self.assertEqual(file_rows(url), [row])

    def test_batch_delete_checks_all_before_deleting(self):
        # 先校验全部文件的路径与配置再删：编号在后的记录路径不合法时什么都不删（Java 逐个删，先删掉前一条的存储内容再报错）
        url = upload("a.txt", TEXT, unique_dir())["data"]
        good = file_rows(url)[0][0]
        bad = int(run_sql("INSERT INTO infra_file (config_id, name, path, url, type, size) "
                          f"VALUES ({_STATE['db']}, 'b.txt', '../b.txt', 'http://cdn.example/b.txt', 'text/plain', 1); "
                          "SELECT LAST_INSERT_ID();")[-1][0])
        self.assertLess(good, bad)
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{good},{bad}"), FILE_PATH_INVALID)
        self.assertEqual(download(url)[:3:2], (200, TEXT))
        self.assertEqual([row[0] for row in file_rows(url)], [good])

    def test_local_storage(self):
        try:
            use_master(_STATE["local"])
            directory = unique_dir()
            url = upload("a.png", PNG, directory)["data"]
            row = file_rows(url)[0]
            self.assertEqual(row[1], _STATE["local"])
            on_disk = os.path.join(_STATE["base_path"], row[3])
            with open(on_disk, "rb") as stored:
                self.assertEqual(stored.read(), PNG)
            status, headers, body = download(url)
            self.assertEqual((status, body, headers["Content-Type"]), (200, PNG, "image/png"))
            # 同路径再传：先写同目录的临时文件再改名替换，目录里不留临时文件
            self.assertEqual(upload("a.png", PNG + b"\0", directory)["data"], url)
            with open(on_disk, "rb") as stored:
                self.assertEqual(stored.read(), PNG + b"\0")
            self.assertEqual(os.listdir(os.path.dirname(on_disk)), [os.path.basename(on_disk)])
            self.assertEqual(download(url)[2], PNG + b"\0")
            # 目录本身不是文件：404
            self.assertEqual(download(f"/admin-api/infra/file/{_STATE['local']}/get/{directory}")[0], 404)
            self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
            self.assertFalse(os.path.exists(on_disk))
            self.assertEqual(download(url)[0], 404)
        finally:
            use_master(_STATE["db"])

    def test_permission_and_tenant_ignore(self):
        tenant_id = create_tenant("e2e 文件租户 " + tag())
        _, _, username, password = granted_user(tenant_id, [])
        token = login_token(tenant_id, username, password)
        # 上传只需登录；记录不分租户，根租户能查到，下载不需要租户头
        url = upload("a.txt", TEXT, unique_dir(), token=token, tenant_id=tenant_id)["data"]
        file_id = file_rows(url)[0][0]
        self.assertEqual(file_call("GET", "/get", id=file_id)["data"]["url"], url)
        self.assertEqual(download(url)[0], 200)
        self.assertEqual(api("GET", "/infra/file/get", token=token, tenant_id=tenant_id, query={"id": file_id}),
                         FORBIDDEN)
        self.assertEqual(api("DELETE", "/infra/file/delete", token=token, tenant_id=tenant_id,
                             query={"id": file_id}), FORBIDDEN)


if __name__ == "__main__":
    unittest.main()
