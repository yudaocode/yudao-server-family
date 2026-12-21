# /// script
# dependencies = ["pyftpdlib==2.1.0"]
# ///
"""宿主机上的 FTP 主动模式回连。独立临时目录，控制管道关闭即退出。"""

import logging
import os
import select
import sys
import tempfile

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

logging.basicConfig(level=logging.WARNING)
with tempfile.TemporaryDirectory(prefix="family-ftp-") as root:
    accounts = DummyAuthorizer()
    accounts.add_user(os.environ["E2E_FILE_FTP_USER"], os.environ["E2E_FILE_FTP_PASSWORD"], root, perm="elradfmw")
    FTPHandler.authorizer = accounts
    server = FTPServer(("127.0.0.1", 0), FTPHandler)
    print(server.socket.getsockname()[1], flush=True)
    while not select.select([sys.stdin], [], [], 0)[0]:
        server.serve_forever(timeout=0.2, blocking=False, handle_exit=False)
    server.close_all()
