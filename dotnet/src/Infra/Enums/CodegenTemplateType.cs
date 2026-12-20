namespace Yudao.Module.Infra.Enums;

/// <summary>
/// 代码生成的模板类型，对应 Java CodegenTemplateTypeEnum。
/// </summary>
public static class CodegenTemplateType
{
    /// <summary>单表（增删改查）。</summary>
    public const int One = 1;

    /// <summary>树表（增删改查）。</summary>
    public const int Tree = 2;

    /// <summary>主子表 - 主表 - 普通模式。</summary>
    public const int MasterNormal = 10;

    /// <summary>主子表 - 主表 - ERP 模式。</summary>
    public const int MasterErp = 11;

    /// <summary>主子表 - 主表 - 内嵌模式。</summary>
    public const int MasterInner = 12;

    /// <summary>主子表 - 子表。</summary>
    public const int Sub = 15;
}
