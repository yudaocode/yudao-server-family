namespace Yudao.Module.Infra.File;

/// <summary>
/// 文件配置、文件与数据库存储的文件内容用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class FileTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_file_config", ["id", "name", "storage", "remark", "master", "config", "creator", "create_time", "updater", "update_time",
            "deleted"]),
        new("infra_file", ["id", "config_id", "name", "path", "url", "type", "size", "creator", "create_time", "updater", "update_time",
            "deleted"]),
        new("infra_file_content", ["id", "config_id", "path", "content", "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
