namespace Yudao.Module.Infra.Config;

/// <summary>
/// 参数配置用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class ConfigTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_config", ["id", "category", "type", "name", "config_key", "value", "visible", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
