"""PHP 外置文件存储与 e2e/go/test_infra_file_storage.py 不同的部分（php/AGENTS.md 第 9、13 节），连本轮专用的 SFTP、
FTP 容器（run.sh --file-storage），不使用 mock；没有提供 E2E_FILE_* 时整体跳过。

- FTP 的 Active 照 Java 用主动模式（PORT）读写，e2e/go 的用例按 Go 没有实现主动模式断言系统异常；非法模式、错误密码、
  连不上仍按系统异常。
- 删除幂等（同 Rust）：SFTP 上文件已被别处删掉时删除记录成功（Java 的 rm 抛异常、记录保留）；记录的路径是目录时
  按系统异常，目录与其中的文件都不删（phpseclib 的 delete 默认递归）。
- 登记失败保留对象（同 Java FileServiceImpl#doCreateFile 先 upload 后 insert、不删对象）：S3、FTP、SFTP 各用两份指向
  同一位置的配置，域名超长的配置上传后 URL 超出 infra_file.url 长度，按系统异常、没有记录；对象仍在，经正常配置的
  下载接口（各存储器真实的读取路径，S3 即 bodyResource）读回原内容。同日同名并发上传的顺序由集成测试
  FileServiceTest 固定验证。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：FtpFileClient#doInit（hutool FtpMode.valueOf）、
FtpFileClient#upload、#getStream，SftpFileClient#delete（JSch rm），FileServiceImpl#doCreateFile。
"""

import hashlib
import os
import unittest

import e2e_support
from e2e_support import env, json_long, run_sql, sql_string
from test_infra_file import (PNG, SYSTEM_ERROR, config_call, create_config, download, file_call, file_rows, master_ids,
                             unique_dir, upload)
from test_infra_file_storage import S3_VARS, make_bucket, s3_config, server_get
from test_system_admin import ok, root_token, tag

SFTP_VARS = ("E2E_FILE_SFTP_HOST", "E2E_FILE_SFTP_PORT", "E2E_FILE_SFTP_USER", "E2E_FILE_SFTP_PASSWORD",
             "E2E_FILE_SFTP_BASE_PATH", "E2E_FILE_SFTP_CONTAINER")
FTP_VARS = ("E2E_FILE_FTP_HOST", "E2E_FILE_FTP_PORT", "E2E_FILE_FTP_USER", "E2E_FILE_FTP_PASSWORD",
            "E2E_FILE_FTP_BASE_PATH")
_STATE = {}


def skip_reason(names):
    lost = [name for name in names if not os.environ.get(name)]
    return bool(lost), "未提供 " + "、".join(lost) + "（e2e/php/run.sh --file-storage）" if lost else ""


def setUpModule():
    _STATE["token"] = root_token()
    _STATE["original_master"] = master_ids()
    _STATE["configs"] = []


def tearDownModule():
    for master in _STATE.get("original_master", [])[:1]:
        config_call("PUT", "/update-master", id=master)
    for config_id in _STATE.get("configs", []):
        config_call("DELETE", "/delete", id=config_id)


def new_config(name, storage, config):
    config_id = create_config(f"e2e-php {name} {tag()}", storage, config)
    _STATE["configs"].append(config_id)
    return config_id


def use_master(config_id):
    assert config_call("PUT", "/update-master", id=config_id) == ok(True)


def upload_ok(filename, content, directory):
    result = upload(filename, content, directory, token=_STATE["token"])
    assert result["code"] == 0, result
    return result["data"]


def ftp_config(base_path, **overrides):
    return {"basePath": base_path, "domain": env("E2E_BASE_URL"), "host": os.environ["E2E_FILE_FTP_HOST"],
            "port": int(os.environ["E2E_FILE_FTP_PORT"]), "username": os.environ["E2E_FILE_FTP_USER"],
            "password": os.environ["E2E_FILE_FTP_PASSWORD"], "mode": "Passive", **overrides}


@unittest.skipIf(*skip_reason(FTP_VARS))
class FtpModeTest(unittest.TestCase):
    maxDiff = None

    def test_active_mode_reads_and_writes(self):
        base_path = os.environ["E2E_FILE_FTP_BASE_PATH"].rstrip("/") + "/e2e-php-active-" + tag()
        config_id = new_config("FTP Active", 11, ftp_config(base_path, mode="Active"))
        url = config_call("GET", "/test", id=config_id)["data"]
        self.assertTrue(url.startswith(f"{env('E2E_BASE_URL')}/admin-api/infra/file/{config_id}/get/public/"), url)
        status, headers, body = download(url)
        self.assertEqual((status, headers["Content-Type"], body[:3]), (200, "image/jpeg", b"\xff\xd8\xff"))
        use_master(config_id)
        directory = unique_dir()
        url = upload_ok("a.png", PNG, directory)
        row = file_rows(url)[0]
        self.assertEqual(download(url)[0:3:2], (200, PNG))
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        self.assertEqual(download(url)[0:3:2], (404, b""))

    def test_invalid_modes_and_credentials(self):
        base_path = os.environ["E2E_FILE_FTP_BASE_PATH"].rstrip("/") + "/e2e-php-modes-" + tag()
        for mode in ("Bogus", "passive", "PASSIVE"):
            config_id = new_config("FTP " + mode, 11, ftp_config(base_path, mode=mode))
            self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR, mode)
        config_id = new_config("FTP 错误密码", 11, ftp_config(base_path, password="wrong-" + tag()))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)
        config_id = new_config("FTP 不可达", 11, ftp_config(base_path, port=1))
        self.assertEqual(config_call("GET", "/test", id=config_id), SYSTEM_ERROR)


def sftp_exec(*command):
    return e2e_support._docker("exec", os.environ["E2E_FILE_SFTP_CONTAINER"], *command)


@unittest.skipIf(*skip_reason(SFTP_VARS))
class SftpDeleteTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.base_path = os.environ["E2E_FILE_SFTP_BASE_PATH"].rstrip("/") + "/e2e-php-" + tag()
        cls.config_id = new_config("SFTP", 12, {
            "basePath": cls.base_path, "domain": env("E2E_BASE_URL"), "host": os.environ["E2E_FILE_SFTP_HOST"],
            "port": int(os.environ["E2E_FILE_SFTP_PORT"]), "username": os.environ["E2E_FILE_SFTP_USER"],
            "password": os.environ["E2E_FILE_SFTP_PASSWORD"]})

    def setUp(self):
        use_master(self.config_id)

    def full(self, path):
        return os.environ.get("E2E_FILE_SFTP_CONTAINER_ROOT", "") + self.base_path + "/" + path

    def md5(self, path):
        out = sftp_exec("sh", "-c", f"if [ -f '{self.full(path)}' ]; then md5sum '{self.full(path)}'; else echo MISSING; fi")
        return "" if out.startswith("MISSING") else out.split()[0]

    def test_delete_missing_file_succeeds(self):
        url = upload_ok("gone.png", PNG, unique_dir())
        row = file_rows(url)[0]
        self.assertEqual(self.md5(row[3]), hashlib.md5(PNG).hexdigest())
        sftp_exec("rm", "-f", self.full(row[3]))
        self.assertEqual(file_call("DELETE", "/delete", id=row[0]), ok(True))
        self.assertEqual(file_rows(url), [])

    def test_delete_directory_is_rejected(self):
        directory = unique_dir()
        url = upload_ok("keep.png", PNG, directory)
        path = file_rows(url)[0][3]
        run_sql("INSERT INTO infra_file (config_id, name, path, url, type, size) VALUES "
                f"({self.config_id}, 'dir', {sql_string(directory)}, 'http://x/dir', 'text/plain', 1);")
        record = int(run_sql(f"SELECT MAX(id) FROM infra_file WHERE config_id = {self.config_id} "
                             f"AND path = {sql_string(directory)};")[0][0])
        self.assertEqual(file_call("DELETE", "/delete", id=record), SYSTEM_ERROR)
        self.assertEqual(file_call("GET", "/get", id=record)["data"]["id"], json_long(record))
        self.assertEqual(self.md5(path), hashlib.md5(PNG).hexdigest())


LONG_DOMAIN = "http://a.example/" + "d" * 1100


def sftp_config(base_path, **overrides):
    return {"basePath": base_path, "domain": env("E2E_BASE_URL"), "host": os.environ["E2E_FILE_SFTP_HOST"],
            "port": int(os.environ["E2E_FILE_SFTP_PORT"]), "username": os.environ["E2E_FILE_SFTP_USER"],
            "password": os.environ["E2E_FILE_SFTP_PASSWORD"], **overrides}


class RegistrationFailureKeepsObjectTest(unittest.TestCase):
    """域名超长的配置让登记失败；对象保留，经同一位置的正常配置读回。"""

    maxDiff = None

    def check(self, storage, normal_config, long_config):
        normal = new_config(f"{storage} 正常", storage, normal_config)
        failing = new_config(f"{storage} 超长域名", storage, long_config)
        directory = unique_dir()
        use_master(normal)
        seed = file_rows(upload_ok("seed.png", PNG, directory))[0][3]
        path = seed.rsplit("/", 1)[0] + "/kept.png"
        use_master(failing)
        self.assertEqual(upload("kept.png", PNG, directory, token=_STATE["token"]), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_file WHERE path = {sql_string(path)};")[0][0], "0")
        status, _, body = server_get(normal, path)
        self.assertEqual((status, body), (200, PNG))

    @unittest.skipIf(*skip_reason(S3_VARS))
    def test_s3(self):
        bucket = "e2e-php-keep-" + tag()
        make_bucket(bucket, False)
        self.check(20, s3_config(bucket, False), s3_config(bucket, True, domain=LONG_DOMAIN))

    @unittest.skipIf(*skip_reason(FTP_VARS))
    def test_ftp(self):
        base_path = os.environ["E2E_FILE_FTP_BASE_PATH"].rstrip("/") + "/e2e-php-keep-" + tag()
        self.check(11, ftp_config(base_path), ftp_config(base_path, domain=LONG_DOMAIN))

    @unittest.skipIf(*skip_reason(SFTP_VARS))
    def test_sftp(self):
        base_path = os.environ["E2E_FILE_SFTP_BASE_PATH"].rstrip("/") + "/e2e-php-keep-" + tag()
        self.check(12, sftp_config(base_path), sftp_config(base_path, domain=LONG_DOMAIN))
