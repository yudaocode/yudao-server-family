using System.Text.Json;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.File.Client;

namespace Yudao.Module.Infra.File;

public sealed class FileConfigSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("配置名不能为空")]
    public string? Name { get; set; }

    [NotNull("存储器不能为空")]
    public int? Storage { get; set; }

    /// <summary>Map&lt;String, Object&gt;：只接受 JSON 对象。</summary>
    [NotNull("存储配置不能为空")]
    public JsonElement? Config { get; set; }

    public string? Remark { get; set; }
}

public sealed class FileConfigPageReqVO : PageParam
{
    public string? Name { get; set; }

    public int? Storage { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class FileConfigRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public int Storage { get; init; }

    public bool Master { get; init; }

    /// <summary>库里的配置为空白时为 null（AbstractJsonTypeHandler 对空白 JSON 返回 null）。</summary>
    public FileClientConfig? Config { get; init; }

    public string? Remark { get; init; }

    public DateTime CreateTime { get; init; }

    internal static FileConfigRespVO Of(FileConfigDO row, FileClientConfig? config) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Storage = row.Storage,
        Master = row.Master,
        Config = config,
        Remark = row.Remark,
        CreateTime = row.CreateTime,
    };
}

public sealed class FileCreateReqVO
{
    [NotNull("文件配置编号不能为空")]
    public long? ConfigId { get; set; }

    [NotNull("文件路径不能为空")]
    public string? Path { get; set; }

    [NotNull("原文件名不能为空")]
    public string? Name { get; set; }

    [NotNull("文件 URL不能为空")]
    public string? Url { get; set; }

    /// <summary>由服务端按文件名识别的类型覆盖。</summary>
    public string? Type { get; set; }

    public long? Size { get; set; }
}

public sealed class FilePageReqVO : PageParam
{
    public string? Path { get; set; }

    public string? Type { get; set; }

    public DateTime?[]? CreateTime { get; set; }
}

public sealed class FileRespVO
{
    public long Id { get; init; }

    public long? ConfigId { get; init; }

    public string Path { get; init; } = "";

    public string? Name { get; init; }

    public string Url { get; init; } = "";

    public string? Type { get; init; }

    public long? Size { get; init; }

    public DateTime CreateTime { get; init; }

    internal static FileRespVO Of(FileDO row) => new()
    {
        Id = row.Id,
        ConfigId = row.ConfigId,
        Path = row.Path,
        Name = row.Name,
        Url = row.Url,
        Type = row.Type,
        Size = row.Size,
        CreateTime = row.CreateTime,
    };
}

public sealed class FilePresignedUrlRespVO
{
    public long ConfigId { get; init; }

    public string UploadUrl { get; init; } = "";

    public string Url { get; init; } = "";

    public string Path { get; init; } = "";
}

/// <summary>上传的文件：Name 是原文件名（可为 null 或空串），Size 是 multipart 部分的字节数，Content 须可回读（Seek）。</summary>
public sealed record FileUpload(string? Name, long Size, Stream Content);

/// <summary>下载的内容与文件名；Content 为 null 表示文件不存在。</summary>
public sealed record FileDownload(Stream? Content, string Filename);
