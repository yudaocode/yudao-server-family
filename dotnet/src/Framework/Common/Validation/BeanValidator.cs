using System.ComponentModel.DataAnnotations;
using System.Reflection;
using System.Text.Json;

namespace Yudao.Framework.Common.Validation;

/// <summary>
/// 对应 Java <c>ValidationUtils#validate</c>：对一个对象的全部属性约束与 <see cref="IValidatableObject"/> 收集违规，
/// 与 DataAnnotations 的 <c>Validator.TryValidateObject</c> 不同，属性有违规时也会继续执行 <see cref="IValidatableObject"/>
/// （Bean Validation 一次返回所有违规）。
/// </summary>
public static class BeanValidator
{
    /// <summary>
    /// 返回全部违规，格式同 <c>ConstraintViolationException#getMessage</c>：<c>属性: 文案</c>，多条用 <c>, </c> 连接，没有违规为 null。
    /// 属性按声明顺序，同一属性的约束按注解顺序（Hibernate 的实际顺序不确定，见 dotnet/AGENTS.md 第 13 节）。
    /// </summary>
    public static string? Validate(object instance, IServiceProvider? services = null)
    {
        ArgumentNullException.ThrowIfNull(instance);
        var violations = new List<string>();
        foreach (var property in instance.GetType().GetProperties(BindingFlags.Public | BindingFlags.Instance))
        {
            if (property.GetIndexParameters().Length > 0)
            {
                continue;
            }
            var name = JsonNamingPolicy.CamelCase.ConvertName(property.Name);
            var value = property.GetValue(instance);
            var context = new ValidationContext(instance, services, null) { MemberName = property.Name, DisplayName = name };
            foreach (var attribute in property.GetCustomAttributes<ValidationAttribute>(inherit: true))
            {
                if (attribute.GetValidationResult(value, context) is { } result)
                {
                    violations.Add($"{name}: {result.ErrorMessage}");
                }
            }
        }
        if (instance is IValidatableObject validatable)
        {
            foreach (var result in validatable.Validate(new ValidationContext(instance, services, null)))
            {
                if (result is null || result == ValidationResult.Success)
                {
                    continue;
                }
                var member = result.MemberNames.FirstOrDefault();
                var name = member is null ? "" : JsonNamingPolicy.CamelCase.ConvertName(member);
                violations.Add($"{name}: {result.ErrorMessage}");
            }
        }
        return violations.Count == 0 ? null : string.Join(", ", violations);
    }
}
