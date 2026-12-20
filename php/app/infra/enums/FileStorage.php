<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 文件存储器（FileStorageEnum）。
 */
final class FileStorage
{
    /** 数据库。 */
    public const int DB = 1;
    /** 本地磁盘。 */
    public const int LOCAL = 10;
    /** FTP 服务器。 */
    public const int FTP = 11;
    /** SFTP 服务器。 */
    public const int SFTP = 12;
    /** S3 协议的对象存储。 */
    public const int S3 = 20;
}
