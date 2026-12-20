namespace Yudao.Framework.ApiLog;

/// <summary>
/// 访问日志的操作分类，对应 Java OperateTypeEnum。
/// </summary>
public static class OperateType
{
    /// <summary>查询。</summary>
    public const int Get = 1;

    /// <summary>新增。</summary>
    public const int Create = 2;

    /// <summary>修改。</summary>
    public const int Update = 3;

    /// <summary>删除。</summary>
    public const int Delete = 4;

    /// <summary>导出。</summary>
    public const int Export = 5;

    /// <summary>导入。</summary>
    public const int Import = 6;

    /// <summary>其它（上述都不是时）。</summary>
    public const int Other = 0;
}
