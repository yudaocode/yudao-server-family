"""文件客户端（DB、LOCAL）、测试上传与文件记录的查询、删除（PHP 阶段 11），上传、下载、前端直传登记与预签名（阶段 12）。
共用契约在 e2e/go/test_infra_file.py；其中 LOCAL 用宿主机临时目录的用例在 run_tests.py 排除，PHP 的对应行为在这里断言。
S3、FTP、SFTP 的真实读写见 e2e/go/test_infra_file_storage.py 与 test_php_file_storage.py（run.sh --file-storage）。

文件记录在这里直接写库（模拟上传后的登记），存储内容由 /infra/file-config/test 或上传经真实客户端写入，或直接写库、写盘。
LOCAL 存储的 basePath 指向 run.sh 挂进 FPM 容器的本轮目录（E2E_LOCAL_FILE_SERVER_DIR），用例在宿主机的同一目录
（E2E_LOCAL_FILE_HOST_DIR）核对落盘结果。上传要切换主配置，模块结束时恢复原来的主配置。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- FileConfigController#testFileConfig（infra:file-config:query）、FileConfigServiceImpl#testFileConfig：校验存在后用该配置
  上传 resources/file/erweima.jpg 到 `public/{IdUtil.fastSimpleUUID()}.jpg`，返回 URL，不写 infra_file
- AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{编码后的 path}`
- DBFileClient（insert 一行 infra_file_content；delete 为 FileContentMapper#deleteByConfigIdAndPath）、LocalFileClient
  （getFilePath 拼 basePath；delete 为 hutool FileUtil.del，文件或目录都删、不存在不报错）
- FileController 的 get、page、delete、delete-list 与权限码；FileServiceImpl#deleteFile 先校验存在与路径再删存储与记录，
  deleteFileList 先 selectByIds；FileMapper#selectPage（path、type 模糊，createTime 区间，id 倒序）；FileDO @TenantIgnore
- erweima.jpg：18385 字节，SHA-256 6318848e…b970e（Java resources 原文件）
- FileController#uploadFile（只需登录）、#getFileContent（`/{configId}/get/**` 免登录、忽略租户，文件不存在 HTTP 404
  空响应体）、FileServiceImpl#createFile、#presignPutUrl（DB、LOCAL 的 presignPutUrl 抛 UnsupportedOperationException）、
  FileTypeUtils#writeAttachment

PHP 专属（php/AGENTS.md 第 13 节）：删除先校验全部文件再删（同 Go）；`/get` 之后没有 `/` 时不匹配路由（同 Go）。
multipart 正文由框架自己解析，要求 public/.user.ini 关闭 enable_post_data_reading，上传成功即说明设置在 FPM 里生效。
"""

import hashlib
import os
import re
import secrets
import unittest

from e2e_support import create_tenant, env, is_postgres, request, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, root_token, tag

SYSTEM_ERROR = error(500, "系统异常")
FILE_NOT_EXISTS = error(1_001_003_001, "文件不存在")
FILE_PATH_INVALID = error(1_001_003_003, "文件路径不正确")
CONFIG_NOT_EXISTS = error(1_001_006_000, "文件配置不存在")

CLASS_PREFIX = "cn.iocoder.yudao.module.infra.framework.file.core.client."
DB_CLASS = CLASS_PREFIX + "db.DBFileClientConfig"
LOCAL_CLASS = CLASS_PREFIX + "local.LocalFileClientConfig"
TEST_IMAGE_SIZE = 18385
TEST_IMAGE_SHA256 = "6318848e882d8a7e7e82789d87608f684ee52d41966bfc8cad3ce15aad2b970e"

_STATE = {}
JS_SAFE_INTEGER = 9007199254740991


def wire(value):
    """Long 的线格式（NumberSerializer）：严格落在 ±9007199254740991 之间输出数字，否则输出字符串。"""
    number = int(value)
    return number if -JS_SAFE_INTEGER < number < JS_SAFE_INTEGER else str(number)


def config_call(method, endpoint, payload=None, **query):
    return api(method, "/infra/file-config" + endpoint, payload, query=query or None)


def file_call(method, endpoint, payload=None, **query):
    return api(method, "/infra/file" + endpoint, payload, query=query or None)


def create_config(name, storage, config):
    created = config_call("POST", "/create", {"name": name, "storage": storage, "config": config})
    assert created["code"] == 0, created
    return created["data"]


def insert_raw_config(name, storage, config_text):
    """直接写库的配置（模拟历史数据），返回编号。"""
    return int(run_sql("INSERT INTO infra_file_config (name, storage, master, config) VALUES "
                       f"({sql_string(name)}, {storage}, b'0', {sql_string(config_text)}); SELECT LAST_INSERT_ID();")[-1][0])


def insert_file(config_id, path, name="a.png", file_type="image/png", size=3, url=None):
    """直接登记一条文件记录（模拟上传后的登记），返回编号。"""
    config = "NULL" if config_id is None else str(config_id)
    url = url or f"http://cdn.example/{path}"
    return int(run_sql("INSERT INTO infra_file (config_id, name, path, url, type, size) VALUES "
                       f"({config}, {sql_string(name)}, {sql_string(path)}, {sql_string(url)}, {sql_string(file_type)}, "
                       f"{size}); SELECT LAST_INSERT_ID();")[-1][0])


def file_row(file_id):
    """库里的 (deleted, updater)。"""
    return tuple(run_sql(f"SELECT deleted + 0, updater FROM infra_file WHERE id = {file_id};")[0])


def bytes_literal(hex_text):
    """二进制字面量：MySQL X'..'（longblob），PostgreSQL bytea。"""
    return f"decode('{hex_text}', 'hex')" if is_postgres() else f"X'{hex_text}'"


def contents(config_id, path):
    """infra_file_content 里该配置、路径的 [(deleted, 字节数, SHA-256, creator, updater)]，按编号升序。"""
    sha = "encode(sha256(content), 'hex')" if is_postgres() else "SHA2(content, 256)"
    return [(int(r[0]), int(r[1]), r[2], r[3], r[4]) for r in run_sql(
        f"SELECT deleted + 0, LENGTH(content), {sha}, creator, updater FROM infra_file_content "
        f"WHERE config_id = {config_id} AND path = {sql_string(path)} ORDER BY id;")]


def test_url_path(url, config_id):
    """测试上传返回的 URL 形如 `{base}/admin-api/infra/file/{配置编号}/get/public/{32 位十六进制}.jpg`，返回 path。"""
    prefix = f"{env('E2E_BASE_URL')}/admin-api/infra/file/{config_id}/get/"
    match = re.fullmatch(re.escape(prefix) + r"(public/[0-9a-f]{32}\.jpg)", url)
    assert match, url
    return match.group(1)


def host_path(*parts):
    return os.path.join(env("E2E_LOCAL_FILE_HOST_DIR"), *parts)


def make_dirs(*parts):
    """在宿主机建目录，逐级放开权限，FPM 容器里的进程用户才能在里面写入、删除。"""
    path = env("E2E_LOCAL_FILE_HOST_DIR")
    for part in parts:
        path = os.path.join(path, part)
        if not os.path.isdir(path):
            os.mkdir(path)
            os.chmod(path, 0o777)
    return path


def master_ids():
    return [int(row[0]) for row in run_sql(
        "SELECT id FROM infra_file_config WHERE master = b'1' AND deleted = b'0' ORDER BY id;")]


def use_master(config_id):
    assert config_call("PUT", "/update-master", id=config_id) == ok(True)


def upload(filename, content, directory):
    """以超级管理员上传 file 部件（filename 为 None 时不带 file 部件），directory 作为文本字段。"""
    boundary = "e2e" + secrets.token_hex(8)
    chunks = []
    if filename is not None:
        chunks += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'
                   .encode("utf-8"), content, b"\r\n"]
    chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="directory"\r\n\r\n{directory}\r\n'
                  f'--{boundary}--\r\n'.encode("utf-8"))
    headers = {**bearer(root_token()), "Content-Type": "multipart/form-data; boundary=" + boundary}
    return request("POST", "/admin-api/infra/file/upload", headers=headers, data=b"".join(chunks))


def download(path_or_url, method="GET"):
    """匿名、不带租户头下载；返回 (状态, 响应头, 字节)。"""
    base = env("E2E_BASE_URL")
    path = path_or_url[len(base):] if path_or_url.startswith(base) else path_or_url
    return request(method, path, raw=True)


def uploaded_row(url):
    """按 URL 取唯一一条未删除的文件记录 (编号, 配置编号, 名称, 路径, 类型, 大小)。"""
    rows = [(int(r[0]), int(r[1]), r[2], r[3], r[4], int(r[5])) for r in run_sql(
        "SELECT id, config_id, name, path, type, size FROM infra_file "
        f"WHERE url = {sql_string(url)} AND deleted = b'0' ORDER BY id;")]
    assert len(rows) == 1, rows
    return rows[0]


def setUpModule():
    base = env("E2E_BASE_URL")
    _STATE["original_master"] = master_ids()
    _STATE["local_dir"] = "local-" + tag()
    make_dirs(_STATE["local_dir"])
    _STATE["db"] = create_config("e2e-php 数据库 " + tag(), 1, {"domain": base})
    _STATE["local"] = create_config("e2e-php 本地 " + tag(), 10, {
        "basePath": env("E2E_LOCAL_FILE_SERVER_DIR") + "/" + _STATE["local_dir"], "domain": base})
    _STATE["s3"] = create_config("e2e-php S3 " + tag(), 20, {
        "endpoint": "http://127.0.0.1:1", "domain": "http://127.0.0.1:1/e2e", "bucket": "e2e",
        "accessKey": "e2e-placeholder", "accessSecret": "e2e-placeholder", "enablePathStyleAccess": True,
        "enablePublicAccess": False})


def tearDownModule():
    for master in _STATE.get("original_master", [])[:1]:
        use_master(master)


class FileConfigTestUploadTest(unittest.TestCase):
    maxDiff = None

    def test_db_writes_content_row_only(self):
        url = config_call("GET", "/test", id=_STATE["db"])["data"]
        path = test_url_path(url, _STATE["db"])
        rows = contents(_STATE["db"], path)
        self.assertEqual([row[:3] for row in rows], [(0, TEST_IMAGE_SIZE, TEST_IMAGE_SHA256)])
        # 创建者、更新者是当前登录用户（DefaultDBFieldHandler#insertFill）
        self.assertNotIn(rows[0][3], ("", None))
        self.assertEqual(rows[0][3], rows[0][4])
        # 不登记 infra_file
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_file WHERE path = {sql_string(path)};"), [["0"]])
        # 每次一个新的 UUID 路径
        self.assertNotEqual(test_url_path(config_call("GET", "/test", id=_STATE["db"])["data"], _STATE["db"]), path)

    def test_local_writes_file_under_base_path(self):
        url = config_call("GET", "/test", id=_STATE["local"])["data"]
        path = test_url_path(url, _STATE["local"])
        with open(host_path(_STATE["local_dir"], path), "rb") as stored:
            data = stored.read()
        self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (TEST_IMAGE_SIZE, TEST_IMAGE_SHA256))
        second = test_url_path(config_call("GET", "/test", id=_STATE["local"])["data"], _STATE["local"])
        # 先写同目录临时文件再改名，目录里只有两次上传的文件，没有留下临时文件
        self.assertEqual(sorted(os.listdir(host_path(_STATE["local_dir"], "public"))),
                         sorted([os.path.basename(path), os.path.basename(second)]))

    def test_errors(self):
        self.assertEqual(config_call("GET", "/test", id=999_999_999), CONFIG_NOT_EXISTS)
        # S3 连不上服务：系统异常
        self.assertEqual(config_call("GET", "/test", id=_STATE["s3"]), SYSTEM_ERROR)
        # 空白的历史配置读成 null、库里 storage 与 @class 不一致：构造客户端失败（系统异常）
        blank = insert_raw_config("e2e-php 空白 " + tag(), 1, "")
        mismatched = insert_raw_config("e2e-php 不一致 " + tag(), 1, '{"@class":"%s","basePath":"/tmp","domain":"%s"}'
                                       % (LOCAL_CLASS, env("E2E_BASE_URL")))
        self.assertEqual(config_call("GET", "/test", id=blank), SYSTEM_ERROR)
        self.assertEqual(config_call("GET", "/test", id=mismatched), SYSTEM_ERROR)
        # basePath 已被普通文件占用，建不了目录：系统异常
        blocker = "blocker-" + tag()
        with open(host_path(blocker), "wb") as handle:
            handle.write(b"x")
        occupied = create_config("e2e-php 占用 " + tag(), 10, {
            "basePath": env("E2E_LOCAL_FILE_SERVER_DIR") + "/" + blocker, "domain": env("E2E_BASE_URL")})
        self.assertEqual(config_call("GET", "/test", id=occupied), SYSTEM_ERROR)
        self.assertEqual(config_call("GET", "/test"), error(400, "请求参数缺失:id"))

    def test_permission(self):
        tenant_id = create_tenant("e2e-php 文件租户 " + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:file-config:query"])
        token = login_token(tenant_id, username, password)
        url = api("GET", "/infra/file-config/test", token=token, tenant_id=tenant_id, query={"id": _STATE["db"]})["data"]
        test_url_path(url, _STATE["db"])
        _, _, username, password = granted_user(tenant_id, [])
        plain = login_token(tenant_id, username, password)
        self.assertEqual(api("GET", "/infra/file-config/test", token=plain, tenant_id=tenant_id,
                             query={"id": _STATE["db"]}), FORBIDDEN)
        self.assertEqual(request("GET", f"/admin-api/infra/file-config/test?id={_STATE['db']}"), UNAUTHORIZED)


class FileRecordTest(unittest.TestCase):
    maxDiff = None

    def test_get_and_page(self):
        prefix = "e2e-php/" + tag()
        first = insert_file(_STATE["db"], prefix + "/a.png", size=3)
        # infra_file.size 是 int 列（FileDO.size 为 Integer）：取上界
        second = insert_file(_STATE["db"], prefix + "/b.txt", name="b.txt", file_type="text/plain", size=2_147_483_647)
        removed = insert_file(_STATE["db"], prefix + "/c.png")
        run_sql(f"UPDATE infra_file SET deleted = b'1' WHERE id = {removed};")
        got = file_call("GET", "/get", id=first)["data"]
        self.assertIsInstance(got.pop("createTime"), int)
        self.assertEqual(got, {"id": wire(first), "configId": wire(_STATE["db"]), "path": prefix + "/a.png",
                               "name": "a.png", "url": f"http://cdn.example/{prefix}/a.png", "type": "image/png",
                               "size": 3})
        self.assertEqual(file_call("GET", "/get", id=removed), FILE_NOT_EXISTS)
        self.assertEqual(file_call("GET", "/get", id=999_999_999), FILE_NOT_EXISTS)

        page = file_call("GET", "/page", pageNo=1, pageSize=10, path=prefix)["data"]
        self.assertEqual((page["total"], [row["id"] for row in page["list"]]), (2, [wire(second), wire(first)]))
        self.assertEqual(page["list"][0]["size"], 2_147_483_647)
        page = file_call("GET", "/page", pageNo=1, pageSize=10, path=prefix, type="text")["data"]
        self.assertEqual([row["id"] for row in page["list"]], [wire(second)])
        page = file_call("GET", "/page", pageNo=1, pageSize=10, path=prefix,
                         createTime=["2000-01-01 00:00:00", "2000-01-02 00:00:00"])["data"]
        self.assertEqual(page, {"list": [], "total": 0})

    def test_delete_db_content_and_record(self):
        path = test_url_path(config_call("GET", "/test", id=_STATE["db"])["data"], _STATE["db"])
        # 同一路径的第二行内容（DB 存储器不去重），以及另一个配置下同一路径的内容
        run_sql("INSERT INTO infra_file_content (config_id, path, content) VALUES "
                f"({_STATE['db']}, {sql_string(path)}, {bytes_literal('00')}), "
                f"({_STATE['local']}, {sql_string(path)}, {bytes_literal('01')});")
        file_id = insert_file(_STATE["db"], path, name="erweima.jpg", file_type="image/jpeg", size=TEST_IMAGE_SIZE)
        before = contents(_STATE["db"], path)
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), ok(True))
        deleted, updater = file_row(file_id)
        self.assertEqual(deleted, "1")
        self.assertNotIn(updater, ("", None))
        # 该配置该路径的内容都逻辑删除；delete(wrapper) 不改 updater
        self.assertEqual(contents(_STATE["db"], path), [(1,) + row[1:] for row in before])
        self.assertEqual([row[0] for row in contents(_STATE["local"], path)], [0])
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), FILE_NOT_EXISTS)

    def test_delete_local_file_and_directory(self):
        path = test_url_path(config_call("GET", "/test", id=_STATE["local"])["data"], _STATE["local"])
        file_id = insert_file(_STATE["local"], path, name="erweima.jpg", file_type="image/jpeg")
        self.assertTrue(os.path.isfile(host_path(_STATE["local_dir"], path)))
        self.assertEqual(file_call("DELETE", "/delete", id=file_id), ok(True))
        self.assertFalse(os.path.exists(host_path(_STATE["local_dir"], path)))
        self.assertEqual(file_row(file_id)[0], "1")
        # 存储里已经没有的文件：删除照常成功（FileUtil.del 不存在时不报错）
        missing = insert_file(_STATE["local"], "gone/" + tag() + ".png")
        self.assertEqual(file_call("DELETE", "/delete", id=missing), ok(True))
        # 记录的路径在磁盘上是目录：FileUtil.del 递归删除
        directory = "dir-" + tag()
        make_dirs(_STATE["local_dir"], directory, "inner")
        with open(host_path(_STATE["local_dir"], directory, "inner", "x.txt"), "wb") as handle:
            handle.write(b"x")
        folder = insert_file(_STATE["local"], directory)
        self.assertEqual(file_call("DELETE", "/delete", id=folder), ok(True))
        self.assertFalse(os.path.exists(host_path(_STATE["local_dir"], directory)))

    def test_delete_list(self):
        paths = [test_url_path(config_call("GET", "/test", id=_STATE["db"])["data"], _STATE["db"]) for _ in range(2)]
        ids = [insert_file(_STATE["db"], path, name="erweima.jpg") for path in paths]
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{ids[0]},{ids[1]},999999999"), ok(True))
        self.assertEqual([file_row(file_id)[0] for file_id in ids], ["1", "1"])
        self.assertEqual([contents(_STATE["db"], path)[0][0] for path in paths], [1, 1])
        self.assertEqual(file_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)
        self.assertEqual(file_call("DELETE", "/delete-list", ids=","), ok(True))

    def test_delete_list_checks_all_before_deleting(self):
        # 编号在后的记录路径不合法：什么都不删（Java 逐个删，先删掉前一条的存储内容再报错）
        path = test_url_path(config_call("GET", "/test", id=_STATE["db"])["data"], _STATE["db"])
        good = insert_file(_STATE["db"], path, name="erweima.jpg")
        bad = insert_file(_STATE["db"], "../b.txt", name="b.txt")
        self.assertLess(good, bad)
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{good},{bad}"), FILE_PATH_INVALID)
        self.assertEqual(file_row(good)[0], "0")
        self.assertEqual(contents(_STATE["db"], path)[0][0], 0)
        self.assertEqual(file_call("DELETE", "/delete", id=bad), FILE_PATH_INVALID)

    def test_delete_rejections_keep_record(self):
        no_config = insert_file(None, "e2e-php/" + tag() + "/a.png")
        on_s3 = insert_file(_STATE["s3"], "e2e-php/" + tag() + "/a.png")
        gone_config = create_config("e2e-php 待删 " + tag(), 1, {"domain": env("E2E_BASE_URL")})
        on_gone = insert_file(gone_config, "e2e-php/" + tag() + "/a.png")
        self.assertEqual(config_call("DELETE", "/delete", id=gone_config), ok(True))
        self.assertEqual(file_call("DELETE", "/delete", id=no_config), SYSTEM_ERROR)
        self.assertEqual(file_call("DELETE", "/delete", id=on_s3), SYSTEM_ERROR)
        self.assertEqual(file_call("DELETE", "/delete", id=on_gone), SYSTEM_ERROR)
        self.assertEqual([file_row(file_id)[0] for file_id in (no_config, on_s3, on_gone)], ["0", "0", "0"])

    def test_permission_and_tenant_ignore(self):
        file_id = insert_file(_STATE["db"], "e2e-php/" + tag() + "/a.png")
        tenant_id = create_tenant("e2e-php 文件租户 " + tag())
        _, _, username, password = granted_user(tenant_id, ["infra:file:query"])
        token = login_token(tenant_id, username, password)
        # 记录不分租户：别的租户有权限时同样查得到
        self.assertEqual(api("GET", "/infra/file/get", token=token, tenant_id=tenant_id, query={"id": file_id})["data"]["id"],
                         wire(file_id))
        self.assertEqual(api("DELETE", "/infra/file/delete", token=token, tenant_id=tenant_id, query={"id": file_id}),
                         FORBIDDEN)
        self.assertEqual(request("GET", f"/admin-api/infra/file/get?id={file_id}"), UNAUTHORIZED)
        self.assertEqual(file_row(file_id)[0], "0")


PNG = bytes.fromhex("89504e470d0a1a0a0000000d494844520000000100000001080200000090775"
                    "3de0000000049454e44ae426082")
TEXT = b"Hello world\nsecond line\n"


class FileUploadDownloadTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        use_master(_STATE["db"])

    def test_test_upload_downloads_back(self):
        # 测试上传写入的 erweima.jpg 经下载原样读回：普通图片 inline，文件名取路径最后一段（没有登记记录）
        for config_id in (_STATE["db"], _STATE["local"]):
            url = config_call("GET", "/test", id=config_id)["data"]
            filename = os.path.basename(test_url_path(url, config_id))
            status, headers, body = download(url)
            self.assertEqual((status, len(body), hashlib.sha256(body).hexdigest()), (200, TEST_IMAGE_SIZE, TEST_IMAGE_SHA256))
            self.assertEqual((headers["Content-Type"], headers["Content-Disposition"], headers["X-Content-Type-Options"],
                              headers.get("Content-Security-Policy")),
                             ("image/jpeg", f"inline;filename=\"{filename}\";filename*=UTF-8''{filename}", "nosniff", None))

    def test_local_upload_download_delete(self):
        try:
            use_master(_STATE["local"])
            directory = "e2e/" + tag()
            url = upload("a.png", PNG, directory)["data"]
            row = uploaded_row(url)
            self.assertEqual((row[1], row[2], row[4], row[5]), (_STATE["local"], "a.png", "image/png", len(PNG)))
            self.assertRegex(row[3], "^" + re.escape(directory) + r"/\d{8}/a\.png$")
            on_disk = host_path(_STATE["local_dir"], row[3])
            with open(on_disk, "rb") as stored:
                self.assertEqual(stored.read(), PNG)
            status, headers, body = download(url)
            self.assertEqual((status, body, headers["Content-Type"]), (200, PNG, "image/png"))
            # 查询串不属于路径
            self.assertEqual(download(url + "?x=1")[2], PNG)
            # 同路径再传：替换磁盘上的内容，目录里不留临时文件
            self.assertEqual(upload("a.png", PNG + b"\0", directory)["data"], url)
            with open(on_disk, "rb") as stored:
                self.assertEqual(stored.read(), PNG + b"\0")
            self.assertEqual(os.listdir(os.path.dirname(on_disk)), [os.path.basename(on_disk)])
            self.assertEqual(download(url)[2], PNG + b"\0")
            # 目录本身不是文件：404
            self.assertEqual(download(f"/admin-api/infra/file/{_STATE['local']}/get/{directory}")[:3:2], (404, b""))
            self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
            self.assertFalse(os.path.exists(on_disk))
            self.assertEqual(download(url)[:3:2], (404, b""))
        finally:
            use_master(_STATE["db"])

    def test_s3_unreachable(self):
        # S3 连不上服务：下载、上传按系统异常；预签名只在本地计算，照常返回地址（同 Java、Go）
        self.assertEqual(request("GET", f"/admin-api/infra/file/{_STATE['s3']}/get/a.png"), SYSTEM_ERROR)
        try:
            use_master(_STATE["s3"])
            self.assertEqual(upload("a.txt", TEXT, "e2e/" + tag()), SYSTEM_ERROR)
            directory = "e2e/" + tag()
            data = file_call("GET", "/presigned-url", name="a.png", directory=directory)["data"]
            self.assertEqual((data["configId"], list(data)), (wire(_STATE["s3"]), ["configId", "uploadUrl", "url", "path"]))
            self.assertRegex(data["path"], "^" + re.escape(directory) + r"/\d{8}/a\.png$")
            for key in ("uploadUrl", "url"):
                self.assertTrue(data[key].startswith(f"http://127.0.0.1:1/e2e/{data['path']}?X-Amz-"), data[key])
            # 类型与路径的校验在取客户端之前
            self.assertEqual(upload("a.exe", bytes(range(256)), "e2e/" + tag()), error(1_001_003_004, "不支持的文件类型"))
        finally:
            use_master(_STATE["db"])

    def test_download_paths(self):
        db = _STATE["db"]
        status, headers, body = download(f"/admin-api/infra/file/{db}/get/e2e/none-{tag()}.png")
        self.assertEqual((status, body), (404, b""))
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get/C:/x.png"), FILE_PATH_INVALID)
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get/a/./x.png"), FILE_PATH_INVALID)
        self.assertEqual(request("GET", "/admin-api/infra/file/999999999/get/a.png"), SYSTEM_ERROR)
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get/"), SYSTEM_ERROR)
        # 配置编号不是数字：参数类型错误（400）
        self.assertEqual(request("GET", "/admin-api/infra/file/x/get/a.png")["code"], 400)
        # `get` 之后没有 `/`：不匹配路由（同 Go），匿名 401，登录后 404
        self.assertEqual(request("GET", f"/admin-api/infra/file/{db}/get"), UNAUTHORIZED)
        self.assertEqual(api("GET", f"/infra/file/{db}/get"), error(404, f"请求地址不存在:admin-api/infra/file/{db}/get"))
        # 路径放行只对 GET、HEAD：匿名的其它方法按未登录（同 Go）
        self.assertEqual(request("POST", f"/admin-api/infra/file/{db}/get/a.png"), UNAUTHORIZED)

    def test_upload_record_and_type(self):
        directory = "e2e/" + tag()
        url = upload("", TEXT, directory)["data"]
        row = uploaded_row(url)
        self.assertEqual((row[2], row[4], row[5]), (hashlib.sha256(TEXT).hexdigest() + ".txt", "text/plain", len(TEXT)))
        status, headers, body = download(url)
        self.assertEqual((status, body, headers["Content-Type"]), (200, TEXT, "text/plain"))
        self.assertEqual(headers["Content-Disposition"],
                         f"attachment;filename=\"{row[2]}\";filename*=UTF-8''{row[2]}")
        self.assertEqual(upload(None, b"", directory), invalid("文件附件不能为空"))
        self.assertEqual(request("POST", "/admin-api/infra/file/upload"), UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
