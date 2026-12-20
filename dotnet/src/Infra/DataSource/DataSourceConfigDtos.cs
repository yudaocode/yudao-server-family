using Yudao.Framework.Common.Validation;

namespace Yudao.Module.Infra.DataSource;

public sealed class DataSourceConfigSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("数据源名称不能为空")]
    public string? Name { get; set; }

    [NotNull("数据源连接不能为空")]
    public string? Url { get; set; }

    [NotNull("用户名不能为空")]
    public string? Username { get; set; }

    [NotNull("密码不能为空")]
    public string? Password { get; set; }
}

/// <summary>不含密码；主库的 createTime 为 null。</summary>
public sealed class DataSourceConfigRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string Url { get; init; } = "";

    public string Username { get; init; } = "";

    public DateTime? CreateTime { get; init; }

    internal static DataSourceConfigRespVO Of(DataSourceConfig config) => new()
    {
        Id = config.Id,
        Name = config.Name,
        Url = config.Url,
        Username = config.Username,
        CreateTime = config.CreateTime,
    };
}
