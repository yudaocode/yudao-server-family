"""FTP、SFTP 存储器共用的远程路径与超时，对应 Java FtpFileClient、SftpFileClient 里相同的部分。"""

from __future__ import annotations

import re
from typing import Final

from app.framework.common.util.convert import hutool_trim
from app.infra.file.path import get_name

# FtpFileClient、SftpFileClient#CONNECTION_TIMEOUT：连接超时 3 秒
CONNECT_TIMEOUT: Final = 3.0
# FtpFileClient、SftpFileClient#SO_TIMEOUT：读写超时 10 秒（一次读或写等待的上限，不是整个传输的上限）
IO_TIMEOUT: Final = 10.0
# 流式读取、上传时每次读写的长度
CHUNK: Final = 64 * 1024

_DIR_SEPARATORS = re.compile(r"[\\/]+")


class RemoteConfigError(ValueError):
    """FTP、SFTP 的配置无法构造客户端（系统异常）。固定文案，配置里有口令。"""


def remote_path(base_path: str, path: str) -> tuple[str, str, str]:
    """FtpFileClient、SftpFileClient#getFilePath：`basePath/path`（远程路径固定用 `/`）。返回（完整路径，目录，
    文件名）；目录是完整路径去掉文件名之后的部分，以 `/` 结尾（`StrUtil.removeSuffix(filePath, fileName)`）。"""
    file_path = base_path + "/" + path
    name = get_name(file_path)
    directory = file_path[: len(file_path) - len(name)] if name and file_path.endswith(name) else file_path
    return file_path, directory, name


def split_dirs(directory: str) -> list[str]:
    """hutool Ftp#mkDirs、Sftp#mkDirs 的切分，即 Java `StrUtil.trim(dir).split("[\\\\/]+")`：结尾的空串被去掉，开头的
    空串（绝对路径）保留；没有分隔符时原样返回一个元素（可能是空串）。"""
    parts = _DIR_SEPARATORS.split(hutool_trim(directory))
    if len(parts) == 1:
        return parts
    while parts and parts[-1] == "":
        parts.pop()
    return parts
