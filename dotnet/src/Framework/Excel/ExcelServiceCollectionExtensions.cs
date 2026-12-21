using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;

namespace Yudao.Framework.Excel;

/// <summary>Excel 框架层的依赖注入登记。</summary>
public static class ExcelServiceCollectionExtensions
{
    /// <summary>
    /// 登记 <see cref="DictConverter"/> 与 <see cref="ExcelExporter"/>（scoped）。<see cref="IDictDataSource"/> 由 System 模块实现并登记，
    /// 这里不登记。
    /// </summary>
    public static IServiceCollection AddExcel(this IServiceCollection services)
    {
        ArgumentNullException.ThrowIfNull(services);
        services.TryAddScoped<DictConverter>();
        services.TryAddScoped<ExcelExporter>();
        return services;
    }
}
