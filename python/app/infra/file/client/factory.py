"""按配置构造文件存储器，对应 Java FileClientFactoryImpl。"""

from __future__ import annotations

from app.infra.enums import FILE_STORAGE_DB, FILE_STORAGE_FTP, FILE_STORAGE_LOCAL, FILE_STORAGE_S3, FILE_STORAGE_SFTP
from app.infra.file.client.clients import DbClient, LocalClient
from app.infra.file.client.config import ClientConfig, UnknownStorageError
from app.infra.file.client.ftp import FtpClient, new_ftp_client
from app.infra.file.client.s3 import S3Client, new_s3_client
from app.infra.file.client.sftp import SftpClient, new_sftp_client

FileClientType = DbClient | LocalClient | FtpClient | SftpClient | S3Client


def new_file_client(config_id: int, config: ClientConfig) -> FileClientType:
    """按配置构造存储器。FTP 的连接模式不合法、S3 的 endpoint 不合法时抛出（Java 的 doInit 失败，按系统异常）。"""
    storage = config.storage
    if storage == FILE_STORAGE_DB:
        return DbClient(config_id, config.text("domain"))
    if storage == FILE_STORAGE_LOCAL:
        return LocalClient(config_id, config.text("basePath"), config.text("domain"))
    if storage == FILE_STORAGE_FTP:
        return new_ftp_client(config_id, config)
    if storage == FILE_STORAGE_SFTP:
        return new_sftp_client(config_id, config)
    if storage == FILE_STORAGE_S3:
        return new_s3_client(config_id, config)
    raise UnknownStorageError
