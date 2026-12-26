"""外置文件存储（FTP、SFTP、S3）的 HTTP E2E：经真实服务上传、下载、删除，S3 走前端直传。

优先使用公共 E2E_FILE_* 配置，兼容 E2E_FTP_URL、E2E_SFTP_URL、E2E_S3_URL。未提供对应外置服务时跳过。
断言来源（Java 基线 9be291b8）：FtpFileClient、SftpFileClient、S3FileClient、FileServiceImpl.presignPutUrl、
FileServiceImpl.createFile(FileCreateReqVO)。
"""

import os
import secrets
import unittest
import urllib.error
import urllib.parse
import urllib.request

from e2e_support import env, request, run_sql
from test_auth_login import bearer, login
import test_infra_file_storage as storage
from support.workflow_fixtures import PNG, as_id, ok, upload



def optional(name):
    return os.environ.get(name) or None


def remote_config(url, **extra):
    parsed = urllib.parse.urlsplit(url)
    config = {
        "basePath": parsed.path.rstrip("/") + "/e2e-fs",
        "domain": env("E2E_BASE_URL"),
        "host": parsed.hostname,
        "port": parsed.port,
        "username": urllib.parse.unquote(parsed.username),
        "password": urllib.parse.unquote(parsed.password),
    }
    config.update(extra)
    return config


def direct(method, url, data=None, headers=None):
    """直接访问对象存储（不经服务）：返回 (状态, 字节)。"""
    status, _, body = storage.http(method, url, data, headers)
    return status, body


class FileStorageTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = bearer(ok(login())["accessToken"])
        masters = run_sql("SELECT id FROM infra_file_config WHERE master = TRUE AND deleted = 0;")
        self.master = masters[0][0] if masters else None
        self.configs = []

    def tearDown(self):
        if self.master:
            ok(request("PUT", f"/admin-api/infra/file-config/update-master?id={self.master}", headers=self.root, body={}))
        for config in self.configs:
            request("DELETE", f"/admin-api/infra/file-config/delete?id={config}", headers=self.root)

    def use(self, name, storage, config):
        config_id = as_id(ok(request("POST", "/admin-api/infra/file-config/create", headers=self.root, body={
            "name": name, "storage": storage, "config": config})))
        self.configs.append(config_id)
        tested = ok(request("GET", f"/admin-api/infra/file-config/test?id={config_id}", headers=self.root))
        ok(request("PUT", f"/admin-api/infra/file-config/update-master?id={config_id}", headers=self.root, body={}))
        return config_id, tested

    def latest_file(self, config_id):
        page = ok(request("GET", "/admin-api/infra/file/page?pageNo=1&pageSize=10&path=e2e-fs/", headers=self.root))
        files = [item for item in page["list"] if as_id(item["configId"]) == config_id]
        return files[0]

    def proxied(self, config_id, tested, missing_status):
        base = env("E2E_BASE_URL")
        self.assertTrue(tested.startswith(f"{base}/admin-api/infra/file/{config_id}/get/public/"), tested)
        status, headers, payload = request("GET", tested[len(base):], raw=True)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg;charset=UTF-8"))
        self.assertTrue(payload.startswith(b"\xff\xd8"))

        url = ok(upload(self.root, "e2e.png", PNG, directory="e2e-fs"))
        status, headers, payload = request("GET", url[len(base):], raw=True)
        self.assertEqual((status, headers["Content-Type"], payload), (200, "image/png;charset=UTF-8", PNG))
        presigned = request("GET", "/admin-api/infra/file/presigned-url?name=a.png", headers=self.root)
        self.assertEqual((presigned["code"], presigned["msg"]), (500, "系统异常"), presigned)

        ok(request("DELETE", f"/admin-api/infra/file/delete?id={self.latest_file(config_id)['id']}", headers=self.root))
        status, _, payload = request("GET", url[len(base):], raw=True)
        if missing_status == 404:
            self.assertEqual((status, payload), (404, b""))
        else:
            # SFTP：与 Java 一样文件不存在时报 500
            self.assertEqual(status, 200)
            self.assertIn(b'"code":500', payload)

    @unittest.skipIf(storage.missing(storage.FTP_VARS) and not optional("E2E_FTP_URL"), "未提供 FTP 存储")
    def test_ftp_upload_download_delete(self):
        if storage.missing(storage.FTP_VARS):
            config = remote_config(optional("E2E_FTP_URL"), mode="Passive")
        else:
            base = env("E2E_FILE_FTP_BASE_PATH").rstrip("/") + "/e2e-fs-" + secrets.token_hex(4)
            config = storage.ftp_config(base)
        config_id, tested = self.use("e2e-ftp", 11, config)
        self.proxied(config_id, tested, 404)

    @unittest.skipIf(storage.missing(storage.SFTP_VARS) and not optional("E2E_SFTP_URL"), "未提供 SFTP 存储")
    def test_sftp_upload_download_delete(self):
        if storage.missing(storage.SFTP_VARS):
            config = remote_config(optional("E2E_SFTP_URL"))
        else:
            base = env("E2E_FILE_SFTP_BASE_PATH").rstrip("/") + "/e2e-fs-" + secrets.token_hex(4)
            config = storage.sftp_config(base)
        config_id, tested = self.use("e2e-sftp", 12, config)
        self.proxied(config_id, tested, 500)

    @unittest.skipIf(storage.missing(storage.S3_VARS) and not optional("E2E_S3_URL"), "未提供 S3 存储")
    def test_s3_private_presigned_direct_upload(self):
        if storage.missing(storage.S3_VARS):
            parsed = urllib.parse.urlsplit(optional("E2E_S3_URL"))
            config = {
                "endpoint": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}", "bucket": "it-private",
                "accessKey": urllib.parse.unquote(parsed.username), "accessSecret": urllib.parse.unquote(parsed.password),
                "enablePathStyleAccess": True, "enablePublicAccess": False,
            }
        else:
            bucket = "e2e-private-" + secrets.token_hex(5)
            storage.make_bucket(bucket, False)
            config = storage.s3_config(bucket, False)
        config_id, tested = self.use("e2e-s3", 20, config)
        self.assertIn("X-Amz-Signature=", tested)
        self.assertEqual(direct("GET", tested)[0], 200)

        # 后端上传：返回 24 小时 GET 签名
        url = ok(upload(self.root, "e2e.png", PNG, directory="e2e-fs"))
        uploaded = self.latest_file(config_id)["id"]
        self.assertEqual(direct("GET", url), (200, PNG))
        self.assertEqual(direct("GET", url.split("?")[0])[0], 403, "私有桶不签名不可读")

        # 前端直传：presigned-url → PUT → create 登记（url 去掉签名）
        presigned = ok(request("GET", "/admin-api/infra/file/presigned-url?name=%E7%9B%B4%E4%BC%A0.png&directory=e2e-fs",
                               headers=self.root))
        self.assertEqual(as_id(presigned["configId"]), config_id)
        self.assertTrue(presigned["path"].startswith("e2e-fs/") and presigned["path"].endswith("/直传.png"), presigned)
        status, _ = direct("PUT", presigned["uploadUrl"], data=PNG, headers={"Content-Type": "image/png"})
        self.assertEqual(status, 200)
        self.assertEqual(direct("GET", presigned["url"]), (200, PNG))
        created = as_id(ok(request("POST", "/admin-api/infra/file/create", headers=self.root, body={
            "configId": config_id, "url": presigned["url"], "path": presigned["path"], "name": "直传.png",
            "type": "image/png", "size": len(PNG)})))
        record = ok(request("GET", f"/admin-api/infra/file/get?id={created}", headers=self.root))
        self.assertNotIn("?", record["url"])

        for file_id in (created, uploaded):
            ok(request("DELETE", f"/admin-api/infra/file/delete?id={file_id}", headers=self.root))
        self.assertEqual(direct("GET", presigned["url"])[0], 404)
        self.assertEqual(direct("GET", url)[0], 404)


if __name__ == "__main__":
    unittest.main()
