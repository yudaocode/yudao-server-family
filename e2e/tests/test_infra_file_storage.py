"""Infra 文件存储 S3、FTP、SFTP 的真实读写 HTTP E2E（主实例）：连本轮专用的 MinIO、SFTP、FTP 容器，不使用 mock。

外部服务由 Go 或 PHP 的 `run.sh --file-storage` 按本轮创建（只绑 127.0.0.1、随机端口与凭据，结束时删除），地址与凭据
以下列 `E2E_FILE_*` 传给用例进程；调用方自己的同名变量不转发。没有提供时对应的用例组整体跳过并注明缺哪个变量，
默认 `run.sh` 不启动这些服务。

    S3（MinIO，路径风格）：E2E_FILE_S3_ENDPOINT（http://127.0.0.1:端口）、E2E_FILE_S3_ACCESS_KEY、
        E2E_FILE_S3_SECRET_KEY；用例自己建一个公开读桶与一个私有桶（SigV4 签名的 PUT bucket、PUT policy）。
        可选 E2E_FILE_S3_VHOST_ENDPOINT（http://localhost:端口，MinIO 以 MINIO_DOMAIN=localhost 启动，
        bucket.localhost 解析到本机）用于虚拟主机风格。
    SFTP：E2E_FILE_SFTP_HOST、_PORT、_USER、_PASSWORD、_BASE_PATH（服务器上可写的目录，如 /upload）；
        可选 E2E_FILE_SFTP_CONTAINER、E2E_FILE_SFTP_CONTAINER_ROOT（chroot 在宿主上的前缀，如 /home/用户），
        设置后用 docker exec 独立核对服务器上的文件。
    FTP（被动模式）：E2E_FILE_FTP_HOST、_PORT、_USER、_PASSWORD、_BASE_PATH（绝对路径）；可选
        E2E_FILE_FTP_RELATIVE_BASE_PATH（相对登录目录的基础路径）。独立核对用 Python 标准库 ftplib。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- S3FileClient（公开与私有返回的地址、presignGetUrl 的 domain 与 presignDomain 识别、可携带脚本类型的
  Content-Disposition、预签名 24 小时、getStream 对不存在的对象抛异常而不是返回 null）
- FtpFileClient（getStream 对目录或文件不存在的 550 返回 null，下载 404；delFile 对不存在的文件不报错）、
  SftpFileClient（get、rm 对不存在的文件抛异常）
- FileController（下载不存在时 404；presigned-url 只有 S3 支持）、FileServiceImpl#presignPutUrl、createFile
"""

import datetime
import ftplib
import hashlib
import hmac
import io
import json
import os
import re
import unittest
import urllib.error
import urllib.parse
import urllib.request

import e2e_support
from e2e_support import env, json_long, request
from file_fixtures import (
    FILE_PATH_INVALID,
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
    unique_dir,
    upload,
)
from test_system_admin import ok, root_token, tag

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_STATE = {}

BIG_PNG = PNG + bytes(range(256)) * 12000  # 约 3 MB，PNG 文件头决定类型，后面的字节不影响识别
UNICODE_NAME = "中文 a+b.png"
S3_VARS = ("E2E_FILE_S3_ENDPOINT", "E2E_FILE_S3_ACCESS_KEY", "E2E_FILE_S3_SECRET_KEY")
SFTP_VARS = ("E2E_FILE_SFTP_HOST", "E2E_FILE_SFTP_PORT", "E2E_FILE_SFTP_USER", "E2E_FILE_SFTP_PASSWORD",
             "E2E_FILE_SFTP_BASE_PATH")
FTP_VARS = ("E2E_FILE_FTP_HOST", "E2E_FILE_FTP_PORT", "E2E_FILE_FTP_USER", "E2E_FILE_FTP_PASSWORD",
            "E2E_FILE_FTP_BASE_PATH")


def missing(names):
    return [name for name in names if not os.environ.get(name)]


def require(names):
    """缺变量时返回跳过原因，否则返回 None 的反面：用作 skipIf 的条件与原因。"""
    lost = missing(names)
    return bool(lost), "未提供 " + "、".join(lost) + "（本轮专用的外部服务，见文件头）" if lost else ""


def http(method, url, data=None, headers=None):
    """不经代理、不抛 HTTP 错误；返回 (状态, 响应头, 字节)。"""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with _OPENER.open(req, timeout=30) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def strip_query(url):
    return url.split("?", 1)[0]


def sigv4_headers(method, url, body, access_key, secret_key, region="us-east-1"):
    """S3 的 SigV4 请求头签名（只用于用例自己建桶、设置公开读策略）。"""
    parsed = urllib.parse.urlsplit(url)
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date, date = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body).hexdigest()
    quote = lambda text: urllib.parse.quote(text, safe="-_.~")
    query = sorted(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    canonical_query = "&".join(f"{quote(k)}={quote(v)}" for k, v in query)
    signed = {"host": parsed.netloc, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    names = ";".join(sorted(signed))
    canonical = "\n".join([method, urllib.parse.quote(parsed.path or "/", safe="/-_.~"), canonical_query,
                           "".join(f"{k}:{signed[k]}\n" for k in sorted(signed)), names, payload_hash])
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret_key).encode()
    for part in (date, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return {"Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={names}, "
                             f"Signature={signature}",
            "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash}


def s3_admin(method, path, body=b""):
    url = os.environ["E2E_FILE_S3_ENDPOINT"] + path
    headers = sigv4_headers(method, url, body, os.environ["E2E_FILE_S3_ACCESS_KEY"], os.environ["E2E_FILE_S3_SECRET_KEY"])
    return http(method, url, body or None, headers)


def make_bucket(name, public):
    status, _, body = s3_admin("PUT", "/" + name)
    assert status == 200, (status, body)
    if public:
        policy = json.dumps({"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": {"AWS": ["*"]}, "Action": ["s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{name}/*"]}]}).encode()
        status, _, body = s3_admin("PUT", f"/{name}?policy", policy)
        assert status in (200, 204), (status, body)


def server_get(config_id, path):
    """经服务的下载接口（匿名）读取；返回 (状态, 响应头, 字节)。"""
    return download(f"/admin-api/infra/file/{config_id}/get/{urllib.parse.quote(path, safe='/')}")


def server_get_json(config_id, path):
    return request("GET", f"/admin-api/infra/file/{config_id}/get/{urllib.parse.quote(path, safe='/')}")


def setUpModule():
    _STATE["token"] = root_token()
    _STATE["original_master"] = master_ids()
    _STATE["configs"] = []
    if not missing(S3_VARS):
        suffix = tag()
        _STATE["pub_bucket"], _STATE["priv_bucket"] = "e2e-pub-" + suffix, "e2e-priv-" + suffix
        make_bucket(_STATE["pub_bucket"], True)
        make_bucket(_STATE["priv_bucket"], False)


def tearDownModule():
    for master in _STATE.get("original_master", [])[:1]:
        config_call("PUT", "/update-master", id=master)
    for config_id in _STATE.get("configs", []):
        config_call("DELETE", "/delete", id=config_id)


def new_config(name, storage, config):
    config_id = create_config(f"e2e {name} {tag()}", storage, config)
    _STATE["configs"].append(config_id)
    return config_id


def use_master(config_id):
    assert config_call("PUT", "/update-master", id=config_id) == ok(True)


def upload_ok(filename, content, directory):
    result = upload(filename, content, directory, token=_STATE["token"])
    assert result["code"] == 0, result
    return result["data"]


class StorageCase(unittest.TestCase):
    """各存储共用的断言；子类设置 config_id 并实现独立核对。"""

    maxDiff = None
    config_id = None

    def setUp(self):
        use_master(self.config_id)

    def stored_path(self, url):
        rows = file_rows(url)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][1], self.config_id)
        return rows[0]

    def assert_jpeg(self, data):
        self.assertEqual(data[:3], b"\xff\xd8\xff")
        self.assertGreater(len(data), 1000)


# ============================== S3 ==============================

S3_SKIP = require(S3_VARS)


def s3_config(bucket, public, **overrides):
    """overrides 可覆盖任一字段（包括 bucket）。"""
    return {"endpoint": os.environ["E2E_FILE_S3_ENDPOINT"], "bucket": bucket,
            "accessKey": os.environ["E2E_FILE_S3_ACCESS_KEY"], "accessSecret": os.environ["E2E_FILE_S3_SECRET_KEY"],
            "enablePathStyleAccess": True, "enablePublicAccess": public, **overrides}


@unittest.skipIf(*S3_SKIP)
class S3PublicTest(StorageCase):
    """公开读桶：返回的地址是 domain 拼接的直链，匿名可读。"""

    public = True

    @classmethod
    def setUpClass(cls):
        bucket = _STATE["pub_bucket"] if cls.public else _STATE["priv_bucket"]
        cls.bucket = bucket
        cls.endpoint = os.environ["E2E_FILE_S3_ENDPOINT"]
        cls.config_id = new_config("S3 公开" if cls.public else "S3 私有", 20, s3_config(bucket, cls.public))
        cls.object_prefix = f"{cls.endpoint}/{bucket}/"

    def object_url(self, path):
        return self.object_prefix + urllib.parse.quote(path, safe="/+")

    def test_test_upload(self):
        url = config_call("GET", "/test", id=self.config_id)["data"]
        self.assertRegex(strip_query(url), "^" + re.escape(self.object_prefix) + "public/[0-9a-f]{32}\\.jpg$")
        path = strip_query(url)[len(self.object_prefix):]
        status, headers, body = http("GET", url)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg"))
        self.assert_jpeg(body)
        # 经服务下载（服务端用凭据读取）
        status, headers, served = server_get(self.config_id, path)
        self.assertEqual((status, served, headers["Content-Type"]), (200, body, "image/jpeg;charset=UTF-8"))
        self.assert_visibility(path, url)

    def assert_visibility(self, path, url):
        """公开桶：去掉查询串的直链匿名可读；私有桶：直链 403、带签名的地址可读。"""
        direct = http("GET", self.object_url(path))
        if self.public:
            self.assertEqual(url, self.object_url(path))
            self.assertEqual(direct[0], 200)
        else:
            self.assertIn("X-Amz-Signature=", url)
            self.assertEqual(direct[0], 403)
            self.assertEqual(http("GET", url)[0], 200)

    def test_upload_download_delete(self):
        directory = unique_dir()
        url = upload_ok("a.png", BIG_PNG, directory)
        row = self.stored_path(url)
        path = row[3]
        self.assertEqual((row[2], row[4], row[5]), ("a.png", "image/png", len(BIG_PNG)))
        self.assertTrue(path.startswith(directory + "/"))
        self.assertEqual(strip_query(url), self.object_url(path))
        self.assert_visibility(path, url)
        # 上传的内容与读回的一致：存储器直读、经服务下载
        status, headers, body = http("GET", url)
        self.assertEqual((status, body, headers["Content-Type"]), (200, BIG_PNG, "image/png"))
        status, headers, body = server_get(self.config_id, path)
        self.assertEqual((status, body), (200, BIG_PNG))
        self.assertEqual((headers["Content-Type"], headers["Content-Disposition"], headers["X-Content-Type-Options"]),
                         ("image/png;charset=UTF-8", "inline;filename=\"a.png\";filename*=UTF-8''a.png", "nosniff"))
        # 同一路径再上传取最新内容（对象被覆盖，路径不变）
        self.assertEqual(strip_query(upload_ok("a.png", PNG, directory)), strip_query(url))
        self.assertEqual(server_get(self.config_id, path)[2], PNG)
        self.assertEqual(http("GET", url)[2], PNG)
        # 删除后对象消失：直链（私有桶用原来的预签名地址，签名仍有效）404；经服务下载按系统异常，Java 的 getStream
        # 对不存在的对象抛异常
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        self.assertEqual(http("GET", url)[0], 404)
        self.assertEqual(server_get_json(self.config_id, path), SYSTEM_ERROR)
        # 再删一次记录不存在
        self.assertEqual(file_call("DELETE", "/delete", id=row[0])["code"], 1_001_003_001)

    def test_missing_object_is_system_error(self):
        # Java S3FileClient#getStream：NoSuchKeyException 不是返回 null，下载接口不是 404
        self.assertEqual(server_get_json(self.config_id, f"e2e/none-{tag()}.png"), SYSTEM_ERROR)
        self.assertEqual(request("GET", f"/admin-api/infra/file/{self.config_id}/get/C:/x.png"), FILE_PATH_INVALID)

    def test_special_names_and_batch_delete(self):
        directory = unique_dir()
        url = upload_ok(UNICODE_NAME, PNG, directory)
        row = self.stored_path(url)
        self.assertEqual((row[2], row[3].split("/")[-1]), (UNICODE_NAME, UNICODE_NAME))
        # 公开地址按 URL 路径段编码（`+` 原样）；预签名地址按 SigV4 规范编码（`+` 写成 %2B），解码后都是原对象名
        self.assertEqual(urllib.parse.unquote(urllib.parse.urlsplit(url).path).split("/")[-1], UNICODE_NAME)
        if self.public:
            self.assertTrue(url.endswith("/%E4%B8%AD%E6%96%87%20a+b.png"), url)
        self.assertEqual(http("GET", url)[0:3:2], (200, PNG))
        self.assertEqual(server_get(self.config_id, row[3])[2], PNG)
        second = self.stored_path(upload_ok("b.txt", TEXT, directory))
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{row[0]},{second[0]}"), ok(True))
        self.assertEqual(server_get_json(self.config_id, row[3]), SYSTEM_ERROR)
        self.assertEqual(server_get_json(self.config_id, second[3]), SYSTEM_ERROR)

    def test_scriptable_types_download_as_attachment(self):
        directory = unique_dir()
        url = upload_ok("v.svg", SVG, directory)
        row = self.stored_path(url)
        status, headers, body = http("GET", url)
        self.assertEqual((status, body, headers["Content-Disposition"]), (200, SVG, "attachment"))
        if not self.public:
            self.assertEqual(urllib.parse.parse_qs(url.split("?", 1)[1])["response-content-disposition"], ["attachment"])
        # 经服务下载同样按附件、CSP sandbox
        status, headers, body = server_get(self.config_id, row[3])
        self.assertEqual((status, body, headers["Content-Security-Policy"]), (200, SVG, "sandbox"))
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))
        # 普通类型的直链没有 Content-Disposition
        png_url = upload_ok("p.png", PNG, directory)
        self.assertIsNone(http("GET", png_url)[1].get("Content-Disposition"))

    def test_presigned_direct_upload(self):
        directory = unique_dir()
        data = file_call("GET", "/presigned-url", name="direct.png", directory=directory)["data"]
        self.assertEqual(data["configId"], self.config_id)
        self.assertRegex(data["path"], "^" + re.escape(directory) + r"/\d{8}/direct\.png$")
        upload_query = urllib.parse.parse_qs(urllib.parse.urlsplit(data["uploadUrl"]).query)
        self.assertEqual(upload_query["X-Amz-Expires"], ["86400"])
        self.assertEqual(strip_query(data["uploadUrl"]), self.object_url(data["path"]))
        if self.public:
            self.assertEqual(data["url"], self.object_url(data["path"]))
        else:
            self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(data["url"]).query)["X-Amz-Expires"], ["86400"])
        # 前端直传、再登记（URL 的签名参数被去掉）
        self.assertEqual(http("PUT", data["uploadUrl"], PNG)[0], 200)
        created = file_call("POST", "/create", {"configId": data["configId"], "path": data["path"],
                                                "name": "direct.png", "url": data["url"], "type": "image/png",
                                                "size": len(PNG)})
        self.assertEqual(created["code"], 0, created)
        record = file_call("GET", "/get", id=created["data"])["data"]
        self.assertEqual((record["url"], record["type"], record["path"]),
                         (self.object_url(data["path"]), "image/png", data["path"]))
        # 登记后再下载：公开桶直链可读，私有桶直链不可匿名读、签发的预签名地址可读
        self.assertEqual(http("GET", record["url"])[0], 200 if self.public else 403)
        status, _, body = http("GET", data["url"])
        self.assertEqual((status, body), (200, PNG))
        self.assertEqual(server_get(self.config_id, data["path"])[2], PNG)
        # 删除登记的记录同时删除对象
        self.assertEqual(file_call("DELETE", "/delete", id=created["data"]), ok(True))
        self.assertEqual(http("GET", data["url"])[0], 404)

    def test_presigned_scriptable_name(self):
        data = file_call("GET", "/presigned-url", name="x.svg", directory=unique_dir())["data"]
        if self.public:
            self.assertNotIn("?", data["url"])
        else:
            self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(data["url"]).query)
                             ["response-content-disposition"], ["attachment"])
        self.assertEqual(http("PUT", data["uploadUrl"], SVG)[0], 200)
        status, headers, body = http("GET", data["url"])
        self.assertEqual((status, body), (200, SVG))
        if not self.public:
            self.assertEqual(headers["Content-Disposition"], "attachment")

    def test_presigned_validation(self):
        self.assertEqual(file_call("GET", "/presigned-url", name="a.exe")["code"], 1_001_003_004)
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png", directory="../x"), FILE_PATH_INVALID)


@unittest.skipIf(*S3_SKIP)
class S3PrivateTest(S3PublicTest):
    """私有桶：返回的地址是 24 小时的预签名 URL，直链不能匿名读。"""

    public = False

    def test_private_upload_returns_signed_url(self):
        # 上传返回 24 小时的预签名地址，去掉查询串后就是对象的直链
        url = upload_ok("again.png", PNG, unique_dir())
        row = self.stored_path(url)
        self.assertEqual(urllib.parse.parse_qs(url.split("?", 1)[1])["X-Amz-Expires"], ["86400"])
        self.assertEqual(self.object_url(row[3]), strip_query(url))


@unittest.skipIf(*S3_SKIP)
class S3ConfigTest(unittest.TestCase):
    maxDiff = None

    def test_wrong_secret_and_missing_bucket_are_system_errors(self):
        for name, overrides in (("错误密钥", {"accessSecret": "wrong-secret-" + tag()}),
                                ("桶不存在", {"bucket": "e2e-none-" + tag()})):
            config_id = new_config("S3 " + name, 20, {**s3_config(_STATE["priv_bucket"], False), **overrides})
            self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR, name)
            self.assertEqual(request("GET", f"/admin-api/infra/file/{config_id}/get/a.png"), SYSTEM_ERROR, name)

    def test_custom_domain_for_public_access(self):
        # 自定义域名：返回的地址以 domain 为前缀（这里指向同一个公开桶的直链），上传仍走 endpoint
        domain = f"{os.environ['E2E_FILE_S3_ENDPOINT']}/{_STATE['pub_bucket']}"
        config_id = new_config("S3 域名", 20, s3_config(_STATE["pub_bucket"], True, domain=domain))
        use_master(config_id)
        url = upload_ok("d.png", PNG, unique_dir())
        self.assertTrue(url.startswith(domain + "/"), url)
        self.assertEqual(http("GET", url)[2], PNG)

    def test_virtual_host_style(self):
        vhost = os.environ.get("E2E_FILE_S3_VHOST_ENDPOINT")
        if not vhost:
            self.skipTest("未提供 E2E_FILE_S3_VHOST_ENDPOINT")
        host = urllib.parse.urlsplit(vhost).netloc
        for bucket, public in ((_STATE["pub_bucket"], True), (_STATE["priv_bucket"], False)):
            config_id = new_config("S3 虚拟主机", 20, {
                **s3_config(bucket, public), "endpoint": vhost, "domain": f"http://{bucket}.{host}",
                "enablePathStyleAccess": False})
            use_master(config_id)
            url = upload_ok("v.png", PNG, unique_dir())
            self.assertTrue(url.startswith(f"http://{bucket}.{host}/"), url)
            self.assertEqual(http("GET", url)[0:3:2], (200, PNG), url)
            # 去掉签名后的虚拟主机直链：公开桶可读、私有桶 403
            self.assertEqual(http("GET", strip_query(url))[0], 200 if public else 403)


# ============================== SFTP ==============================

SFTP_SKIP = require(SFTP_VARS)


def sftp_config(base_path=None, **overrides):
    return {"basePath": base_path or os.environ["E2E_FILE_SFTP_BASE_PATH"], "domain": env("E2E_BASE_URL"),
            "host": os.environ["E2E_FILE_SFTP_HOST"], "port": int(os.environ["E2E_FILE_SFTP_PORT"]),
            "username": os.environ["E2E_FILE_SFTP_USER"], "password": os.environ["E2E_FILE_SFTP_PASSWORD"], **overrides}


def container_exec(*command):
    return e2e_support._docker("exec", os.environ["E2E_FILE_SFTP_CONTAINER"], *command)


@unittest.skipIf(*SFTP_SKIP)
class SftpTest(StorageCase):
    @classmethod
    def setUpClass(cls):
        cls.base_path = os.environ["E2E_FILE_SFTP_BASE_PATH"].rstrip("/") + "/e2e-" + tag()
        cls.config_id = new_config("SFTP", 12, sftp_config(cls.base_path))

    def server_md5(self, path):
        """服务器上的文件摘要；没有配置容器时返回 None，文件不存在返回 ''。"""
        if not os.environ.get("E2E_FILE_SFTP_CONTAINER"):
            return None
        full = os.environ.get("E2E_FILE_SFTP_CONTAINER_ROOT", "") + self.base_path + "/" + path
        out = container_exec("sh", "-c", f"if [ -f '{full}' ]; then md5sum '{full}'; else echo MISSING; fi")
        return "" if out.startswith("MISSING") else out.split()[0]

    def test_test_upload_and_download(self):
        url = config_call("GET", "/test", id=self.config_id)["data"]
        prefix = f"{env('E2E_BASE_URL')}/admin-api/infra/file/{self.config_id}/get/public/"
        self.assertRegex(url, "^" + re.escape(prefix) + "[0-9a-f]{32}\\.jpg$")
        status, headers, body = download(url)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg;charset=UTF-8"))
        self.assert_jpeg(body)
        expected = self.server_md5("public/" + url[len(prefix):])
        if expected is not None:
            self.assertEqual(expected, hashlib.md5(body).hexdigest())

    def test_upload_download_delete(self):
        directory = unique_dir()
        url = upload_ok("a.png", BIG_PNG, directory)
        row = self.stored_path(url)
        prefix = f"{env('E2E_BASE_URL')}/admin-api/infra/file/{self.config_id}/get/"
        self.assertEqual(url, prefix + row[3])
        self.assertEqual((row[2], row[5]), ("a.png", len(BIG_PNG)))
        self.assertEqual(self.server_md5(row[3]) in (None, hashlib.md5(BIG_PNG).hexdigest()), True)
        status, headers, body = download(url)
        self.assertEqual((status, body, headers["Content-Disposition"]),
                         (200, BIG_PNG, "inline;filename=\"a.png\";filename*=UTF-8''a.png"))
        # 同一路径覆盖：新内容更短，旧内容不残留
        upload_ok("a.png", PNG, directory)
        self.assertEqual(download(url)[2], PNG)
        self.assertEqual(self.server_md5(row[3]) in (None, hashlib.md5(PNG).hexdigest()), True)
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        if os.environ.get("E2E_FILE_SFTP_CONTAINER"):
            self.assertEqual(self.server_md5(row[3]), "")
        # Java SftpFileClient#getStream：JSch get 对不存在的文件抛异常，下载按系统异常，不是 404
        self.assertEqual(request("GET", url[len(env("E2E_BASE_URL")):]), SYSTEM_ERROR)

    def test_missing_file_and_delete_missing(self):
        self.assertEqual(server_get_json(self.config_id, f"e2e/none-{tag()}/a.png"), SYSTEM_ERROR)
        # 文件已被别处删掉：Java 的 rm 抛异常，删除记录按系统异常，记录保留
        url = upload_ok("gone.png", PNG, unique_dir())
        row = self.stored_path(url)
        if os.environ.get("E2E_FILE_SFTP_CONTAINER"):
            full = os.environ.get("E2E_FILE_SFTP_CONTAINER_ROOT", "") + self.base_path + "/" + row[3]
            container_exec("rm", "-f", full)
            self.assertEqual(file_call("DELETE", "/delete", id=row[0]), SYSTEM_ERROR)
            self.assertEqual(file_call("GET", "/get", id=row[0])["data"]["id"], json_long(row[0]))

    def test_special_names(self):
        directory = unique_dir()
        url = upload_ok(UNICODE_NAME, PNG, directory)
        row = self.stored_path(url)
        self.assertTrue(url.endswith("/%E4%B8%AD%E6%96%87%20a+b.png"), url)
        self.assertEqual(download(url)[2], PNG)
        self.assertEqual(self.server_md5(row[3]) in (None, hashlib.md5(PNG).hexdigest()), True)

    def test_presigned_not_supported(self):
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png"), SYSTEM_ERROR)

    def test_wrong_password_and_unreachable(self):
        config_id = new_config("SFTP 错误密码", 12, sftp_config(self.base_path, password="wrong-" + tag()))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)
        config_id = new_config("SFTP 不可达", 12, sftp_config(self.base_path, host="127.0.0.1", port=1))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)


# ============================== FTP ==============================

FTP_SKIP = require(FTP_VARS)


def ftp_config(base_path, **overrides):
    return {"basePath": base_path, "domain": env("E2E_BASE_URL"), "host": os.environ["E2E_FILE_FTP_HOST"],
            "port": int(os.environ["E2E_FILE_FTP_PORT"]), "username": os.environ["E2E_FILE_FTP_USER"],
            "password": os.environ["E2E_FILE_FTP_PASSWORD"], "mode": "Passive", **overrides}


class FtpReader:
    """用 ftplib（被动模式）独立读取服务器上的文件。"""

    def __enter__(self):
        self.ftp = ftplib.FTP(encoding="utf-8")
        self.ftp.connect(os.environ["E2E_FILE_FTP_HOST"], int(os.environ["E2E_FILE_FTP_PORT"]), timeout=15)
        self.ftp.login(os.environ["E2E_FILE_FTP_USER"], os.environ["E2E_FILE_FTP_PASSWORD"])
        self.ftp.set_pasv(True)
        return self

    def __exit__(self, *exc):
        self.ftp.close()

    def read(self, path):
        """返回字节；文件不存在返回 None。"""
        buffer = io.BytesIO()
        try:
            self.ftp.retrbinary("RETR " + path, buffer.write)
        except ftplib.error_perm:
            return None
        return buffer.getvalue()

    def remove(self, path):
        self.ftp.delete(path)


@unittest.skipIf(*FTP_SKIP)
class FtpTest(StorageCase):
    relative = False

    @classmethod
    def setUpClass(cls):
        if cls.relative:
            base = os.environ.get("E2E_FILE_FTP_RELATIVE_BASE_PATH")
            if not base:
                raise unittest.SkipTest("未提供 E2E_FILE_FTP_RELATIVE_BASE_PATH")
        else:
            base = os.environ["E2E_FILE_FTP_BASE_PATH"]
        cls.base_path = base.rstrip("/") + "/e2e-" + tag()
        cls.config_id = new_config("FTP", 11, ftp_config(cls.base_path))

    def remote(self, path):
        return self.base_path + "/" + path

    def test_test_upload_and_download(self):
        url = config_call("GET", "/test", id=self.config_id)["data"]
        prefix = f"{env('E2E_BASE_URL')}/admin-api/infra/file/{self.config_id}/get/public/"
        self.assertRegex(url, "^" + re.escape(prefix) + "[0-9a-f]{32}\\.jpg$")
        status, headers, body = download(url)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg;charset=UTF-8"))
        self.assert_jpeg(body)
        with FtpReader() as ftp:
            self.assertEqual(ftp.read(self.remote("public/" + url[len(prefix):])), body)

    def test_upload_download_delete(self):
        directory = unique_dir()
        url = upload_ok("a.png", BIG_PNG, directory)
        row = self.stored_path(url)
        self.assertEqual(url, f"{env('E2E_BASE_URL')}/admin-api/infra/file/{self.config_id}/get/{row[3]}")
        self.assertEqual((row[2], row[5]), ("a.png", len(BIG_PNG)))
        with FtpReader() as ftp:
            self.assertEqual(ftp.read(self.remote(row[3])), BIG_PNG)
        status, headers, body = download(url)
        self.assertEqual((status, body, headers["Content-Disposition"]),
                         (200, BIG_PNG, "inline;filename=\"a.png\";filename*=UTF-8''a.png"))
        # 同一路径覆盖
        upload_ok("a.png", PNG, directory)
        with FtpReader() as ftp:
            self.assertEqual(ftp.read(self.remote(row[3])), PNG)
        self.assertEqual(download(url)[2], PNG)
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        with FtpReader() as ftp:
            self.assertIsNone(ftp.read(self.remote(row[3])))
        # 文件不存在：FTP 550 返回 nil，下载 404、空响应体
        self.assertEqual(download(url)[0:3:2], (404, b""))

    def test_missing_file_and_directory_are_404(self):
        # 目录不存在与文件不存在都是 550
        self.assertEqual(server_get(self.config_id, f"e2e/none-{tag()}/a.png")[0:3:2], (404, b""))
        directory = unique_dir()
        url = upload_ok("a.png", PNG, directory)
        row = self.stored_path(url)
        self.assertEqual(server_get(self.config_id, row[3].replace("a.png", "b.png"))[0:3:2], (404, b""))

    def test_delete_record_whose_file_is_gone(self):
        # hutool Ftp#delFile 对不存在的文件只返回 false：删除记录成功
        url = upload_ok("gone.png", PNG, unique_dir())
        row = self.stored_path(url)
        with FtpReader() as ftp:
            ftp.remove(self.remote(row[3]))
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))

    def test_special_names_and_batch_delete(self):
        directory = unique_dir()
        url = upload_ok(UNICODE_NAME, PNG, directory)
        row = self.stored_path(url)
        self.assertTrue(url.endswith("/%E4%B8%AD%E6%96%87%20a+b.png"), url)
        self.assertEqual(download(url)[2], PNG)
        with FtpReader() as ftp:
            self.assertEqual(ftp.read(self.remote(row[3])), PNG)
        second = self.stored_path(upload_ok("b.txt", TEXT, directory))
        self.assertEqual(file_call("DELETE", "/delete-list", ids=f"{row[0]},{second[0]}"), ok(True))
        self.assertEqual((download(url)[0], server_get(self.config_id, second[3])[0]), (404, 404))

    def test_presigned_not_supported(self):
        self.assertEqual(file_call("GET", "/presigned-url", name="a.png"), SYSTEM_ERROR)

    def test_modes_and_credentials(self):
        # 主动模式读写见 FtpModeTest，非法模式与 Hutool FtpMode.valueOf 一样报错。
        for mode in ("Bogus", "passive"):
            config_id = new_config("FTP " + mode, 11, ftp_config(self.base_path, mode=mode))
            self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR, mode)
        config_id = new_config("FTP 错误密码", 11, ftp_config(self.base_path, password="wrong-" + tag()))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)
        config_id = new_config("FTP 不可达", 11, ftp_config(self.base_path, port=1))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)


@unittest.skipIf(*FTP_SKIP)
class FtpRelativeTest(FtpTest):
    """基础路径是相对登录目录的相对路径（hutool 按登录目录解析）。"""

    relative = True


if __name__ == "__main__":
    unittest.main()
