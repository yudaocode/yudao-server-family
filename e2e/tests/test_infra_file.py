"""Infra 文件配置与文件的 HTTP E2E（主实例），验收数据库（DB）与本地磁盘（LOCAL）两种存储：配置的增删改查、
`@class` 序列化、主配置切换与删除保护、存储配置校验、测试上传；文件上传的类型白名单、按摘要命名与补扩展名、
目录校验、下载的响应头（inline / attachment / CSP sandbox / nosniff）、404 空响应体、路径校验、`+` 字面保留、
前端直传登记（类型一致、去掉 URL 查询串）、查询与删除（同时删除存储里的内容），以及两张表忽略租户。
S3 / FTP / SFTP 的真实读写在 test_infra_file_storage.py（需要本轮专用的外部服务）；这里的 S3 配置使用不可用地址，只断言连接失败时测试上传、读取、删除按系统异常返回。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- FileConfigController、FileConfigServiceImpl（创建 master=false；updateFileConfigMaster 先全部置否再置是；
  删除与批量删除拒绝主配置；三者都先查后写、不加锁，并发时按各自查到的结果继续写；testFileConfig 上传
  public/{uuid}.jpg；getMasterFileClient 为 selectOne）
- FileClientConfig 各实现的校验文案（DBFileClientConfig、LocalFileClientConfig、S3FileClientConfig）
- FileController（upload 只需登录；`/{configId}/get/**` 免登录、忽略租户，文件不存在 HTTP 404）
- FileServiceImpl（validateFileName、validateContentType、appendExtension、generateUploadPath、createFile 登记时
  name 与 path 的类型须一致、removeUrlQuery；deleteFile 先删存储再删记录）、FileTypeUtils#writeAttachment
- 类型识别与下载响应头的期望值取自 Java 探针（go/internal/infra/file/testdata/upload_probe.tsv.gz 的同类样本），
  Content-Type 的字符集取自真实服务的返回
- FileConfigDO、FileDO 标注 @TenantIgnore；infra ErrorCodeConstants 的业务码与文案
"""

import hashlib
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.parse

from e2e_support import (
    create_tenant,
    env,
    is_postgres,
    is_sqlserver,
    json_long,
    request,
    root_admin,
    run_sql,
    wait_blocked_update,
)
from file_fixtures import (
    _STATE,
    ALL_BYTES,
    CONFIG_DELETE_MASTER,
    CONFIG_NOT_EXISTS,
    DB_CLASS,
    FILE_IS_EMPTY,
    FILE_NOT_EXISTS,
    FILE_PATH_INVALID,
    FILE_TYPE_NOT_ALLOWED,
    HTML,
    LOCAL_CLASS,
    PNG,
    SVG,
    SYSTEM_ERROR,
    TEXT,
    config_call,
    create_config,
    download,
    file_call,
    file_rows,
    master_ids,
    multipart,
    setup_files,
    tearDownModule,
    unique_dir,
    upload,
    upload_disposition,
    use_master,
)
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import (
    FORBIDDEN,
    GatedSession,
    api,
    error,
    granted_user,
    invalid,
    login_token,
    ok,
    tag,
)

__all__ = [
    "FILE_PATH_INVALID", "PNG", "SVG", "SYSTEM_ERROR", "TEXT", "config_call", "create_config", "download",
    "file_call", "file_rows", "master_ids", "multipart", "tearDownModule", "unique_dir", "upload",
]


def setUpModule():
    setup_files()


class FileConfigTest(unittest.TestCase):
    maxDiff = None

    def test_get_serializes_class_and_fields_in_order(self):
        base = env("E2E_BASE_URL")
        got = config_call("GET", "/get", id=_STATE["db"])["data"]
        self.assertCountEqual(list(got), ["id", "name", "storage", "master", "config", "remark", "createTime"])
        self.assertEqual({k: v for k, v in got.items() if k not in ("createTime", "name")}, {
            "id": _STATE["db"], "storage": 1, "master": True, "remark": "e2e",
            "config": {"@class": DB_CLASS, "domain": base}})
        self.assertIsInstance(got["createTime"], int)
        local = config_call("GET", "/get", id=_STATE["local"])["data"]["config"]
        self.assertCountEqual(list(local.items()),
                         [("@class", LOCAL_CLASS), ("basePath", _STATE["server_path"]), ("domain", base)])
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
        # 删除照 MyBatis-Plus deleteById 写 updater
        self.assertEqual(run_sql(f"SELECT deleted + 0, updater FROM infra_file_config WHERE id = {config_id};"),
                         [["1", str(root_admin()["user_id"])]])
        self.assertEqual(config_call("DELETE", "/delete", id=config_id), CONFIG_NOT_EXISTS)
        other = create_config(name + "2", 1, {"domain": "http://a.example"})
        self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{other},999999999"), ok(True))
        self.assertEqual(config_call("GET", "/get", id=other), ok(None))
        self.assertEqual(config_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)

    def test_create_with_explicit_id(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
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

    def overlap(self, before, after, send):
        """另一个会话的事务执行 before 后停在闸门处，此时发出请求：观察到请求已读完、写入正被这个事务挡住，才放行它
        执行 after 并提交。返回请求结果；没有观察到等锁即失败，不会退化成先后到达。"""
        gated = GatedSession(before, after)
        self.addCleanup(gated.close)
        gated.wait_at_gate()
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(send()), daemon=True)
        thread.start()
        try:
            wait_blocked_update("infra_file_config", holder=gated.connection)
            self.assertEqual(outcome, [], "请求应在等锁，不应已返回")
            self.assertTrue(gated.sleeping(), "持锁事务应仍停在闸门处")
        finally:
            gated.open()
        thread.join(30)
        gated.join()
        self.assertEqual(len(outcome), 1, "放行后请求应返回")
        return outcome[0]

    def config_flags(self, config_id):
        """(是否删除, 是否主配置)，直接读库。"""
        [[deleted, master]] = run_sql(
            "SELECT CASE WHEN deleted = b'1' THEN 1 ELSE 0 END, CASE WHEN master = b'1' THEN 1 ELSE 0 END "
            f"FROM infra_file_config WHERE id = {config_id};")
        return deleted, master

    def test_master_switch_overlaps_delete(self):
        if is_sqlserver():
            self.skipTest("SQL Server 的锁等待顺序与 Java/MySQL 夹具不同，无法证明先查后写的并发结果")
        # 切换查到目标还在，写入时目标已被并发删除：Java 不加锁也不看更新行数，照样成功；原主配置已置否、目标没有
        # 置是，结果没有主配置
        try:
            target = create_config("e2e 并发主配置 " + tag(), 1, {"domain": "http://a.example"})
            out = self.overlap(f"SELECT id FROM infra_file_config WHERE id = {target} FOR UPDATE",
                               f"UPDATE infra_file_config SET deleted = b'1' WHERE id = {target}",
                               lambda: config_call("PUT", "/update-master", id=target))
            self.assertEqual(out, ok(True))
            self.assertEqual(self.config_flags(target), ("1", "0"))
            self.assertEqual(self.config_flags(_STATE["db"]), ("0", "0"))
            self.assertEqual(master_ids(), [])
        finally:
            use_master(_STATE["db"])
        self.assertEqual(master_ids(), [_STATE["db"]])

    def test_master_delete_overlaps_switch(self):
        if is_sqlserver():
            self.skipTest("SQL Server 的锁等待顺序与 Java/MySQL 夹具不同，无法证明先查后写的并发结果")
        # 单删、批删查到目标不是主配置，写入时目标已被并发切成主配置：Java 照样删除，结果没有主配置
        try:
            for endpoint, query in (("/delete", "id"), ("/delete-list", "ids")):
                with self.subTest(endpoint=endpoint):
                    target = create_config("e2e 并发主配置 " + tag(), 1, {"domain": "http://a.example"})
                    out = self.overlap("SELECT id FROM infra_file_config WHERE deleted = b'0' FOR UPDATE",
                                       "UPDATE infra_file_config SET master = b'0' WHERE deleted = b'0'; "
                                       f"UPDATE infra_file_config SET master = b'1' WHERE id = {target}",
                                       lambda: config_call("DELETE", endpoint, **{query: target}))
                    self.assertEqual(out, ok(True))
                    self.assertEqual(self.config_flags(target), ("1", "1"))
                    self.assertEqual(master_ids(), [])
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
            self.assertEqual((status, headers["Content-Type"], content[:2]),
                             (200, "image/jpeg;charset=UTF-8", b"\xff\xd8"))
            filename = url[len(prefix):]
            self.assertEqual(headers["Content-Disposition"],
                             f"inline;filename=\"{filename}\";filename*=UTF-8''{filename}")
        self.assertTrue(os.listdir(os.path.join(_STATE["base_path"], "public")))
        # S3 连不上服务：测试上传按系统异常（真实读写见 test_infra_file_storage.py）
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

    @staticmethod
    def post_parts(parts, **query):
        """按给定的部件与查询串上传；parts 同 multipart()。"""
        content_type, data = multipart(parts)
        path = "/admin-api/infra/file/upload" + ("?" + urllib.parse.urlencode(query) if query else "")
        return request("POST", path, headers={**bearer(_STATE["token"]), "Content-Type": content_type}, data=data)

    def assert_upload(self, filename, content, stored_name, directory=None, disposition=None):
        directory = directory or unique_dir()
        if disposition is None:
            result = upload(filename, content, directory)
        else:
            result = upload_disposition(disposition, content, directory)
        return self.assert_stored(result, content, stored_name, directory)

    def assert_stored(self, result, content, stored_name, directory):
        base = env("E2E_BASE_URL")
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
        # application.yaml 的 server.servlet.encoding.force 让 CharacterEncodingFilter 先设响应编码，Tomcat 给所有类型补上字符集
        status, headers, body = download(url)
        self.assertEqual((status, body), (200, content))
        self.assertEqual((headers["Content-Type"], headers["Content-Disposition"], headers["X-Content-Type-Options"],
                          headers.get("Content-Security-Policy")),
                         (content_type + ";charset=UTF-8", disposition, "nosniff", "sandbox" if sandbox else None))

    def test_image_inline_and_directory(self):
        directory = unique_dir()
        url, row = self.assert_upload("a.png", PNG, "a.png", directory)
        self.assertEqual(row[4], "image/png")
        self.assert_download(url, PNG, "image/png", "inline;filename=\"a.png\";filename*=UTF-8''a.png")
        page = file_call("GET", "/page", pageNo=1, pageSize=10, path=directory, type="png")["data"]
        # 文件编号超出 JS 安全整数范围（MySQL 种子的自增起点）时按 Java JsonUtils 输出为字符串，否则为数字
        self.assertEqual([item["id"] for item in page["list"]], [json_long(row[0])])
        got = file_call("GET", "/get", id=row[0])["data"]
        self.assertCountEqual(list(got), ["id", "configId", "path", "name", "url", "type", "size", "createTime"])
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
        # 单个部分超过 16 MiB（spring.servlet.multipart.max-file-size）
        self.assertEqual(upload("big.bin", b"\0" * (16 * 1024 * 1024 + 1)), error(400, "上传文件过大，请调整后重试"))

    def test_db_record_failure_keeps_content(self):
        # 文件名超出 infra_file.name 的 varchar(256)：登记失败按系统异常。FileServiceImpl#createFile 没有事务，
        # 先写内容再登记，已写入的内容留在库里，没有文件记录
        directory = unique_dir()
        self.addCleanup(run_sql, f"DELETE FROM infra_file_content WHERE path LIKE '{directory}/%';")
        self.assertEqual(upload("a" * 300 + ".txt", TEXT, directory), SYSTEM_ERROR)
        counts = [run_sql(f"SELECT COUNT(*) FROM {table} WHERE path LIKE '{directory}/%' AND deleted = b'0';")[-1][0]
                  for table in ("infra_file_content", "infra_file")]
        self.assertEqual(counts, ["1", "0"])

    def test_download_errors(self):
        db = _STATE["db"]
        status, _, body = download(f"/admin-api/infra/file/{db}/get/e2e/none-{tag()}.png")
        self.assertEqual((status, body), (404, b""))
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get/C:/x.png"), FILE_PATH_INVALID)
        # Java 9be291b8 的 Tomcat 在进入控制器前拒绝编码斜杠。
        self.assertEqual(download(f"/admin-api/infra/file/{db}/get/..%2Fx.png")[0], 400)
        self.assertEqual(request("GET", "/admin-api/infra/file/999999999/get/a.png"), SYSTEM_ERROR)
        self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['s3']}/get/a.png"), SYSTEM_ERROR)

    def test_presigned_url_not_supported(self):
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png"), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/presigned-url"), error(400, "请求参数缺失:name"))
        self.assertEqual(file_call("GET", "/presigned-url", name="a.exe"), FILE_TYPE_NOT_ALLOWED)
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png", directory="../x"), FILE_PATH_INVALID)

    def test_filename_follows_spring_content_disposition(self):
        # MultipartFile 的分类与原始文件名按 Spring ContentDisposition#parse（StandardMultipartHttpServletRequest）：
        # filename* 优先于 filename，参数名不分大小写，filename 里的 RFC 2047 编码字解码，`filename =` 不算文件名
        self.assert_upload(None, PNG, "中.png", disposition="; filename=\"b.png\"; filename*=UTF-8''%E4%B8%AD.png")
        self.assert_upload(None, PNG, "a.png", disposition='; FILENAME="a.png"')
        self.assert_upload(None, PNG, "中文.png", disposition='; filename="=?UTF-8?B?5Lit5paHLnBuZw==?="')
        self.assertEqual(upload_disposition('; filename ="a.png"', PNG, unique_dir()), invalid("文件附件不能为空"))

    def test_filename_with_backslash(self):
        # ContentDisposition#parse 只把 `\"`、`\\` 还原成一个字符，其余反斜杠原样保留；文件名还原后仍含反斜杠时，
        # FilePathUtils#validateFileName 按路径不正确拒绝，不会只取最后一段
        for params in (r'; filename="C:\a\b.txt"', r'; filename="C:\\a\\b.txt"', r'; filename="a\b.txt"',
                       r"; filename=C:\a\b.txt"):
            with self.subTest(params=params):
                self.assertEqual(upload_disposition(params, TEXT, unique_dir()), FILE_PATH_INVALID)
        self.assert_upload(None, TEXT, 'a"b.txt', disposition=r'; filename="a\"b.txt"')

    def test_directory_from_query(self):
        # FileUploadReqVO 没有 @RequestBody，按请求参数绑定：directory 放在查询串里同样生效，也同样校验
        directory = unique_dir()
        self.assert_stored(self.post_parts([("file", "a.txt", TEXT)], directory=directory), TEXT, "a.txt", directory)
        self.assertEqual(self.post_parts([("file", "a.txt", TEXT)], directory="../x"), invalid("文件目录不正确"))

    def test_file_sent_as_text(self):
        # file 只有文本时，String 转不成 MultipartFile，报类型错误，不是「文件附件不能为空」；同时有文件部件时取文件，
        # 与先后无关（WebDataBinder#bindMultipart 覆盖同名参数）
        string, target = "java.lang.String", "org.springframework.web.multipart.MultipartFile"
        self.assertEqual(self.post_parts([("file", None, "x")]), invalid(
            f"Failed to convert property value of type '{string}' to required type '{target}' for property 'file'; "
            f"Cannot convert value of type '{string}' to required type '{target}' for property 'file': "
            "no matching editors or conversion strategy found"))
        text, file = ("file", None, "x"), ("file", "a.txt", TEXT)
        for parts in ([text, file], [file, text]):
            with self.subTest(first="文本" if parts[0] is text else "文件"):
                directory = unique_dir()
                self.assert_stored(self.post_parts([*parts, ("directory", None, directory)]), TEXT, "a.txt", directory)
        # directory 同时有文本和文件部件时，Spring 先报告 directory 的类型错误，即使 file 也只有文本。
        directory_file = ("directory", "d.txt", "x")
        self.assertEqual(self.post_parts([text, ("directory", None, unique_dir()), directory_file]), invalid(
            "Failed to convert property value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile' "
            "to required type 'java.lang.String' for property 'directory'; Cannot convert value of type "
            "'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile' to required type "
            "'java.lang.String' for property 'directory': no matching editors or conversion strategy found"))

    def test_multipart_limits(self):
        # Tomcat 10.1.55 Connector 默认 maxPartCount=50、maxPartHeaderSize=512（含结尾空行），单个部件上限 16 MiB 取自
        # spring.servlet.multipart.max-file-size；恰好等于上限时成功，超出时 HTTP 200 + 业务码 400
        too_large = error(400, "上传文件过大，请调整后重试")
        for count in (50, 51):
            with self.subTest(parts=count):
                directory = unique_dir()
                result = self.post_parts([("file", "a.txt", TEXT), ("directory", None, directory),
                                          *((f"f{i}", None, "x") for i in range(count - 2))])
                if count == 50:
                    self.assert_stored(result, TEXT, "a.txt", directory)
                else:
                    self.assertEqual(result, too_large)
        params = '; filename="a.txt"\r\nX-Pad: '
        fixed = len('Content-Disposition: form-data; name="file"' + params + "\r\n\r\n")
        self.assert_upload(None, TEXT, "a.txt", disposition=params + "p" * (512 - fixed))
        self.assertEqual(upload_disposition(params + "p" * (513 - fixed), TEXT, unique_dir()), too_large)
        # 16 MiB 整用本地存储：MySQL 的 infra_file_content.content 是 mediumblob，最多 16 MiB - 1。
        # 超出 1 字节见 test_rejections
        self.addCleanup(use_master, _STATE["db"])
        use_master(_STATE["local"])
        size = 16 * 1024 * 1024
        result = upload("big.bin", b"\0" * size, unique_dir())
        self.assertEqual(result["code"], 0, result)
        self.assertEqual([(row[1], row[5]) for row in file_rows(result["data"])], [(_STATE["local"], size)])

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
        # 按路径放行不限方法：匿名 POST 不要求登录，下载路径没有 POST 处理器，
        # 返回 405；其它路径的匿名 POST 仍是 401
        method_error = error(405, "请求方法不正确:Request method 'POST' is not supported")
        self.assertEqual(request("POST", path), method_error)
        self.assertEqual(request("POST", path, headers=bearer(_STATE["token"])), method_error)
        self.assertEqual(request("POST", "/admin-api/infra/file/page"), UNAUTHORIZED)
        # 免登录的 GET 接口（@PermitAll）不覆盖 HEAD：匿名 HEAD 在过滤器返回未登录，响应体被丢弃、只剩 JSON 类型
        status, headers, body = request("HEAD", "/admin-api/system/tenant/simple-list", raw=True)
        self.assertEqual((status, body), (200, b""))

    def test_download_without_path(self):
        # `/{configId}/get` 也匹配 `/get/**`（与 Java 相同），路径为空：Assert.notEmpty 抛出，按系统异常；匿名可访问
        for suffix in ("get", "get/"):
            self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['db']}/{suffix}"), SYSTEM_ERROR)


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
        # HttpUtils#removeUrlQuery 用 hutool UrlBuilder 重新拼接，java.net.URL 不拒绝路径里的控制字符，编码后保留
        created = self.record(url="http://cdn.example/a\x01.png?x=1")
        self.assertEqual(created["code"], 0, created)
        self.assertEqual(file_call("GET", "/get", id=created["data"])["data"]["url"], "http://cdn.example/a%01.png")
        self.assertEqual(file_call("GET", "/get", id=999_999_999), FILE_NOT_EXISTS)

    def test_delete_removes_content(self):
        url = upload("a.txt", TEXT, unique_dir())["data"]
        file_id = file_rows(url)[0][0]
        self.assertEqual(download(url)[0], 200)
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), ok(True))
        self.assertEqual(download(url)[:3:2], (404, b""))
        self.assertEqual(run_sql(f"SELECT updater FROM infra_file WHERE id = {file_id};"), [[str(root_admin()["user_id"])]])
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), FILE_NOT_EXISTS)

        first, second = upload("a.txt", TEXT, unique_dir())["data"], upload("b.txt", TEXT, unique_dir())["data"]
        ids = [file_rows(first)[0][0], file_rows(second)[0][0]]
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{ids[0]},{ids[1]},999999999"), ok(True))
        self.assertEqual((download(first)[0], download(second)[0]), (404, 404))
        self.assertEqual(file_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)

        # 配置是 S3 的记录：首版不支持删除存储内容，按系统异常，记录保留
        s3_record = self.record(configId=_STATE["s3"])["data"]
        self.assertEqual(file_call("DELETE", "/delete", id=s3_record), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/get", id=s3_record)["data"]["id"], s3_record)

    def test_deleted_config_keeps_used_client(self):
        # FileClientFactoryImpl 的客户端只增不减：本进程用过的配置删除后，已有的文件仍能下载、删除
        config = create_config("e2e 待删 " + tag(), 1, {"domain": env("E2E_BASE_URL")})
        use_master(config)
        try:
            url = upload("a.txt", TEXT, unique_dir())["data"]
        finally:
            use_master(_STATE["db"])
        self.assertEqual(download(url)[:3:2], (200, TEXT))
        row = file_rows(url)[0]
        self.assertEqual(config_call("DELETE", "/delete", id=config), ok(True))
        self.assertEqual(config_call("GET", "/get", id=config), ok(None))
        self.assertEqual(download(url)[:3:2], (200, TEXT))
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        self.assertEqual(file_rows(url), [])
        self.assertEqual(run_sql(f"SELECT deleted + 0 FROM infra_file_content WHERE config_id = {config};"), [["1"]])
        self.assertEqual(download(url)[:3:2], (404, b""))

    def test_deleted_config_without_client_fails(self):
        # 从没用过的配置没有客户端，删除后（用过的在重启后同样）下载与删除都按系统异常，记录保留
        config = create_config("e2e 待删 " + tag(), 1, {"domain": env("E2E_BASE_URL")})
        path = f"e2e/rec-{tag()}/a.png"
        file_id = self.record(configId=config, path=path)["data"]
        self.assertEqual(config_call("DELETE", "/delete", id=config), ok(True))
        self.assertEqual(request("GET", f"/admin-api/infra/file/{config}/get/{path}"), SYSTEM_ERROR)
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/get", id=file_id)["data"]["id"], file_id)

    def test_batch_delete_stops_at_invalid_path(self):
        # deleteFileList 逐个校验路径并删存储内容，全部成功后才删记录：遇到不合法的路径即报错，之前处理的内容已删除，记录都保留。
        # selectByIds 不指定排序，不合法的记录可能最先（内容都在）或最后（内容都已删）取出，单独一批定不了结果。
        # 逐轮新建一批，直到已删、保留的内容都出现：先全部校验再删的实现不会有已删的，报错后继续删的不会有保留的
        kept, removed, seen = (200, TEXT), (404, b""), set()
        for _ in range(10):
            first = upload("a.txt", TEXT, unique_dir())["data"]
            bad_url = f"http://cdn.example/{tag()}/b.txt"
            bad = int(run_sql("INSERT INTO infra_file (config_id, name, path, url, type, size) "
                              f"VALUES ({_STATE['db']}, 'b.txt', '../b.txt', '{bad_url}', 'text/plain', 1); "
                              "SELECT LAST_INSERT_ID();")[-1][0])
            last = upload("c.txt", TEXT, unique_dir())["data"]
            ids = [file_rows(first)[0][0], bad, file_rows(last)[0][0]]
            self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{ids[0]},{bad},{ids[2]}"), FILE_PATH_INVALID)
            self.assertEqual([[row[0] for row in file_rows(url)] for url in (first, bad_url, last)],
                             [[file_id] for file_id in ids])
            seen |= {download(first)[:3:2], download(last)[:3:2]}
            self.assertLessEqual(seen, {kept, removed})
            if len(seen) == 2:
                break
        self.assertEqual(seen, {kept, removed})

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
            self.assertEqual((status, body, headers["Content-Type"]),
                             (200, PNG, "image/png;charset=UTF-8"))
            # 同路径再传：先写同目录的临时文件再改名替换，目录里不留临时文件
            self.assertEqual(upload("a.png", PNG + b"\0", directory)["data"], url)
            with open(on_disk, "rb") as stored:
                self.assertEqual(stored.read(), PNG + b"\0")
            self.assertEqual(os.listdir(os.path.dirname(on_disk)), [os.path.basename(on_disk)])
            self.assertEqual(download(url)[2], PNG + b"\0")
            # 目录本身不是文件：404
            self.assertEqual(download(f"/admin-api/infra/file/{_STATE['local']}/get/{directory}")[0], 404)
            # 经符号链接走出 basePath：按系统异常
            # 同一挂载点内的兄弟目录，服务进程也能访问，避免把悬空链接当成越界。
            outside = tempfile.mkdtemp(prefix="yudao-e2e-outside-", dir=os.path.dirname(_STATE["base_path"]))
            os.chmod(outside, 0o755)
            try:
                with open(os.path.join(outside, "secret.txt"), "wb") as secret:
                    secret.write(TEXT)
                link_dir = os.path.join(_STATE["base_path"], directory)
                os.symlink(os.path.relpath(outside, link_dir), os.path.join(link_dir, "link"))
                self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['local']}/get/{directory}/link/secret.txt"),
                                 SYSTEM_ERROR)
            finally:
                shutil.rmtree(outside, ignore_errors=True)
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
