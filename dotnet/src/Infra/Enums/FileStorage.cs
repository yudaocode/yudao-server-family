namespace Yudao.Module.Infra.Enums;

/// <summary>
/// 文件存储器，对应 Java FileStorageEnum。
/// </summary>
public static class FileStorage
{
    /// <summary>数据库（infra_file_content）。</summary>
    public const int Db = 1;

    /// <summary>本地磁盘。</summary>
    public const int Local = 10;

    /// <summary>FTP。</summary>
    public const int Ftp = 11;

    /// <summary>SFTP。</summary>
    public const int Sftp = 12;

    /// <summary>S3 兼容存储。</summary>
    public const int S3 = 20;
}
