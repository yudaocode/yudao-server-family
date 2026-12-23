"""PHP 的 FTP 删除同 Java（hutool Ftp#delFile）：进不去所在目录时报错、保留记录，服务器拒绝删除时照常删除记录。

要用 run.sh --file-storage 提供的 FTP 服务器。
"""

import os
import unittest

import test_storage_protocols as protocols
from test_infra_file import PNG, SYSTEM_ERROR, file_call, file_rows, unique_dir
from test_infra_file_storage import FtpReader
from test_system_admin import ok, tag


def setUpModule():
    protocols.setUpModule()


def tearDownModule():
    protocols.tearDownModule()


@unittest.skipIf(*protocols.skip_reason(protocols.FTP_VARS))
class FtpDeleteTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        base = os.environ["E2E_FILE_FTP_BASE_PATH"].rstrip("/") + "/e2e-php-" + tag()
        protocols.use_master(protocols.new_config("FTP 删除", 11, protocols.ftp_config(base)))
        self.url = protocols.upload_ok("a.png", PNG, unique_dir())
        row = file_rows(self.url)[0]
        self.file_id, self.remote = row[0], f"{base}/{row[3]}"
        self.directory = self.remote.rpartition("/")[0]

    def test_missing_directory_keeps_record(self):
        with FtpReader() as reader:
            reader.remove(self.remote)
            reader.ftp.rmd(self.directory)
        self.assertEqual(file_call("DELETE", "/delete", id=self.file_id), SYSTEM_ERROR)
        self.assertEqual(file_rows(self.url)[0][0], self.file_id)

    def test_refused_delete_removes_record(self):
        with FtpReader() as reader:
            reader.ftp.sendcmd("SITE CHMOD 555 " + self.directory)
            try:
                self.assertEqual(file_call("DELETE", "/delete", id=self.file_id), ok(True))
                self.assertEqual(file_rows(self.url), [])
                self.assertEqual(reader.read(self.remote), PNG)
            finally:
                reader.ftp.sendcmd("SITE CHMOD 755 " + self.directory)


if __name__ == "__main__":
    unittest.main()
