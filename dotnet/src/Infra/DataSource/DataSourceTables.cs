namespace Yudao.Module.Infra.DataSource;

/// <summary>
/// 数据源配置用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class DataSourceTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_data_source_config", ["id", "name", "url", "username", "password", "creator", "create_time", "updater", "update_time",
            "deleted"]),
    ];
}
