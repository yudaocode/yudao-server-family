namespace Yudao.Module.System.Dict;

/// <summary>
/// 字典类型与字典数据用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class DictTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_dict_type", ["id", "name", "type", "status", "remark", "creator", "create_time", "updater", "update_time", "deleted", "deleted_time"]),
        new("system_dict_data", ["id", "sort", "label", "value", "dict_type", "status", "color_type", "css_class", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
