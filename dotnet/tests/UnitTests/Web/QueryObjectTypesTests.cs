using System.Reflection;
using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Xunit;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra;
using Yudao.Module.Infra.Job;
using SystemModuleType = Yudao.Module.System.SystemModule;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象（<see cref="FromQueryObjectAttribute"/>）的属性：类型都有对照的转换规则（不支持的类型在每次请求时报系统异常），参数名按
/// <c>[JsonPropertyName]</c> 优先、否则 camelCase（33144e8 评审 R1-GLM-01）。
/// </summary>
public class QueryObjectTypesTests
{
    private static IEnumerable<Type> QueryObjectTypes() =>
        new[] { typeof(SystemModuleType).Assembly, typeof(InfraModule).Assembly }
            .SelectMany(assembly => assembly.GetTypes())
            .Where(type => typeof(ControllerBase).IsAssignableFrom(type))
            .SelectMany(type => type.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.DeclaredOnly))
            .SelectMany(method => method.GetParameters())
            .Where(parameter => parameter.GetCustomAttribute<FromQueryObjectAttribute>() is not null)
            .Select(parameter => parameter.ParameterType)
            .Distinct();

    [Fact]
    public void EveryQueryObjectPropertyTypeIsSupported()
    {
        var types = QueryObjectTypes().ToList();
        Assert.True(types.Count >= 20, $"只找到 {types.Count} 个查询对象");
        var unsupported = types
            .SelectMany(type => type.GetProperties(BindingFlags.Instance | BindingFlags.Public).Where(property => property.CanWrite)
                .Select(property => (type, property)))
            .Where(pair => !QueryObjectBinder.IsSupported(pair.property.PropertyType))
            .Select(pair => $"{pair.type.Name}.{pair.property.Name}: {pair.property.PropertyType}")
            .ToList();
        Assert.Empty(unsupported);
    }

    private sealed class AliasQuery : PageParam
    {
        [JsonPropertyName("_1")]
        public int? X1 { get; set; }

        [JsonPropertyName("$price")]
        public BigDecimal? Price2 { get; set; }

        public long? CreatorId { get; set; }
    }

    [Fact]
    public void ParameterNamePrefersJsonPropertyName()
    {
        string Name(string property) => QueryObjectBinder.ParameterName(typeof(AliasQuery).GetProperty(property)!);
        Assert.Equal("_1", Name(nameof(AliasQuery.X1)));
        Assert.Equal("$price", Name(nameof(AliasQuery.Price2)));
        Assert.Equal("creatorId", Name(nameof(AliasQuery.CreatorId)));
        Assert.Equal("pageNo", Name(nameof(PageParam.PageNo)));
    }

    private static async Task<JobLogPageReqVO> BindJobLogAsync(string query)
    {
        var http = new DefaultHttpContext();
        http.Request.QueryString = new QueryString("?" + query);
        var context = DefaultModelBindingContext.CreateBindingContext(new ActionContext { HttpContext = http },
            new CompositeValueProvider(), new EmptyModelMetadataProvider().GetMetadataForType(typeof(JobLogPageReqVO)), null, "jobLog");
        await new QueryObjectBinder().BindModelAsync(context);
        return Assert.IsType<JobLogPageReqVO>(context.Result.Model);
    }

    [Fact]
    public async Task ScalarJobTimeRejectsIndexedPathsButAcceptsEmptyBrackets()
    {
        const string T = "2025-02-03%2010:00:00";
        var vo = await BindJobLogAsync("beginTime[]=" + T);
        Assert.Equal(new DateTime(2025, 2, 3, 10, 0, 0), vo.BeginTime);
        await Assert.ThrowsAsync<InvalidOperationException>(() => BindJobLogAsync("beginTime[0]=" + T));
        await Assert.ThrowsAsync<InvalidOperationException>(() => BindJobLogAsync("beginTime=" + T + "&beginTime[0]=bad"));
    }

    [Fact]
    public void LegacyDecimalTypesAreRejected()
    {
        Assert.False(QueryObjectBinder.IsSupported(typeof(decimal?)));
        Assert.False(QueryObjectBinder.IsSupported(typeof(decimal?[])));
        Assert.True(QueryObjectBinder.IsSupported(typeof(BigDecimal?[])));
    }
}
