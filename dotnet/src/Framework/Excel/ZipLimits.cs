namespace Yudao.Framework.Excel;

/// <summary>
/// 导入文件的 zip 防护限额。默认值是家族（Rust、Go、Node）已验收的数字，对应 POI <c>ZipSecureFile</c> 的
/// <c>MAX_FILE_COUNT=1000</c>、<c>MIN_INFLATE_RATIO=0.01</c> 与 100KB 宽限；POI 没有总量上限，家族另加了 256 MiB。
/// </summary>
internal sealed record ZipLimits
{
    public static ZipLimits Default { get; } = new();

    /// <summary>中央目录的条目数上限。</summary>
    public int MaxEntries { get; init; } = 1000;

    /// <summary>实际解压总字节数上限。</summary>
    public long MaxUnzippedBytes { get; init; } = 256L << 20;

    /// <summary>单个条目解压超过这个字节数后才检查压缩比。</summary>
    public long GraceEntryBytes { get; init; } = 100 << 10;

    /// <summary>单个条目解压超过宽限后，解压后字节数与压缩后字节数之比的上限。</summary>
    public int MaxInflateRatio { get; init; } = 100;

    /// <summary>中央目录的字节数上限（正常的 xlsx 只有几百字节；<c>ZipArchive</c> 会一次读完整个中央目录，所以要先限）。</summary>
    public int MaxCentralDirectoryBytes { get; init; } = 4 << 20;
}
