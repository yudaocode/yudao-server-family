namespace Yudao.Framework.Web;

/// <summary>
/// 查询对象的 <c>DateTime?</c> 属性对应 Java 的 <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime</c>：
/// <see cref="FromQueryObjectAttribute"/> 先按该格式转换、失败回退 ISO，错误文案的目标类型带注解。没有该特性的 <c>DateTime?</c> 按不带注解的
/// LocalDateTime（只认 ISO）。数组属性（<c>DateTime?[]</c>、<c>DateOnly?[]</c>）固定按带注解处理，不需要该特性。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class DateTimeFormatAttribute : Attribute;
