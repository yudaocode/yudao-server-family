namespace Yudao.Framework.Web.Json;

/// <summary>
/// 兼容用的标记，现在不起作用：请求体集合字段的元素类型能表示 null（<c>string</c> 等引用类型、<c>long?</c> 等可空值类型）时，
/// <see cref="JsonBody"/> 一律保留 null 成员（Jackson 照收 null 成员）；元素是 <c>long</c> 这类不可空值类型时无处存放 null，仍按系统异常拒绝，
/// 需要保留的字段把元素改成可空类型。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class KeepNullMembersAttribute : Attribute;
