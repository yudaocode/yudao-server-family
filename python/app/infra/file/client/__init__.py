"""文件存储器（对应 Java FileClient 的各实现）与存储配置（FileClientConfig），见同包 clients、ftp、sftp、s3、config，
按配置构造见 factory。"""

from app.infra.file.client.clients import (
    DbClient,
    LocalClient,
    PresignNotSupportedError,
    StorageMismatchError,
    format_file_url,
)
from app.infra.file.client.config import (
    CLASS_PREFIX,
    CONFIG_CLASSES,
    ClientConfig,
    ConfigClass,
    ConfigNumberFormatError,
    StoredConfigError,
    UnknownStorageError,
    big_decimal_string,
    class_of_storage,
    convert_bool,
    convert_config,
    convert_field,
    convert_int,
    convert_string,
    hutool_trim,
    parse_client_config,
    parse_stored_config,
)
from app.infra.file.client.factory import FileClientType, new_file_client
from app.infra.file.client.ftp import FtpClient, FtpOperationError
from app.infra.file.client.s3 import S3Client, S3ConfigError, S3Error
from app.infra.file.client.sftp import SftpClient, SftpOperationError

__all__ = [
    "CLASS_PREFIX",
    "CONFIG_CLASSES",
    "ClientConfig",
    "ConfigClass",
    "ConfigNumberFormatError",
    "DbClient",
    "FileClientType",
    "FtpClient",
    "FtpOperationError",
    "LocalClient",
    "PresignNotSupportedError",
    "S3Client",
    "S3ConfigError",
    "S3Error",
    "SftpClient",
    "SftpOperationError",
    "StorageMismatchError",
    "StoredConfigError",
    "UnknownStorageError",
    "big_decimal_string",
    "class_of_storage",
    "convert_bool",
    "convert_config",
    "convert_field",
    "convert_int",
    "convert_string",
    "format_file_url",
    "hutool_trim",
    "new_file_client",
    "parse_client_config",
    "parse_stored_config",
]
