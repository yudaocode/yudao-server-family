namespace Yudao.Framework.Web.Json;

/// <summary>
/// 请求体集合字段保留 null 成员（元素为引用类型时用；<c>List&lt;long?&gt;</c> 这类可空值类型本来就保留）。只用于 Java 对 null 成员有确定结果、
/// 不会存进库的字段，例如邮件收件人按 Validator.isEmail 过滤（null 不合法，直接丢弃）；其它集合字段含 null 成员仍按系统异常拒绝。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class KeepNullMembersAttribute : Attribute;
