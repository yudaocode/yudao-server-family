namespace Yudao.Module.Infra.Codegen;

/// <summary>
/// 代码生成的表定义与字段定义用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class CodegenTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_codegen_table", ["id", "data_source_config_id", "scene", "table_name", "table_comment", "remark", "module_name",
            "business_name", "class_name", "class_comment", "author", "template_type", "front_type", "parent_menu_id", "master_table_id",
            "sub_join_column_id", "sub_join_many", "tree_parent_column_id", "tree_name_column_id", "creator", "create_time", "updater",
            "update_time", "deleted"]),
        new("infra_codegen_column", ["id", "table_id", "column_name", "data_type", "column_comment", "nullable", "primary_key",
            "ordinal_position", "java_type", "java_field", "dict_type", "example", "create_operation", "update_operation", "list_operation",
            "list_operation_condition", "list_operation_result", "html_type", "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
