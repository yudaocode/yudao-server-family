using System.Reflection;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Abstractions;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Routing;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra;
using Yudao.Module.Infra.Codegen;
using SystemModuleType = Yudao.Module.System.SystemModule;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象绑定（Spring WebDataBinder）的字段标记与 <c>name[]</c>：<c>doBind</c> 先 <c>checkFieldDefaults</c>、再 <c>checkFieldMarkers</c>、最后
/// <c>adaptEmptyArrayIndices</c>，所以 <c>_readStatus=&amp;readStatus[]=true</c> 得到 false（e2e <c>test_read_status_marker</c>，
/// Spring 6.2.19 实跑 time-range-spring-probe-r9.tsv 第 10 行）；没有标记时 <c>name[]</c> 仍然生效。
/// </summary>
public class QueryObjectMarkerTests
{
    private sealed class Query
    {
        public bool? ReadStatus { get; set; }

        public string? Name { get; set; }

        public DateTime?[]? CreateTime { get; set; }
    }

    private static async Task<ModelBindingContext> BindContextAsync(string queryString)
    {
        var http = new DefaultHttpContext();
        http.Request.QueryString = new QueryString(queryString);
        var metadata = new EmptyModelMetadataProvider().GetMetadataForType(typeof(Query));
        var context = DefaultModelBindingContext.CreateBindingContext(
            new ActionContext(http, new RouteData(), new ActionDescriptor()),
            new CompositeValueProvider(), metadata, bindingInfo: null, modelName: "");
        await new QueryObjectBinder().BindModelAsync(context);
        return context;
    }

    private static async Task<Query> BindAsync(string queryString)
    {
        var context = await BindContextAsync(queryString);
        Assert.True(context.Result.IsModelSet, "绑定失败");
        return (Query)context.Result.Model!;
    }

    // Spring 6.2.19 ServletRequestDataBinder + NotifyMessageMyPageReqVO，Java 9be291b。
    [Theory]
    [InlineData("?readStatus=%20abc%20", "java.lang.String", " abc ")]
    [InlineData("?readStatus=%20abc%20&readStatus=true", "java.lang.String[]", " abc ,true")]
    public async Task InvalidBooleanReportsOriginalValues(string query, string source, string values)
    {
        var context = await BindContextAsync(query);
        Assert.False(context.Result.IsModelSet);
        var error = Assert.Single(context.ModelState["readStatus"]!.Errors);
        var exception = Assert.IsType<ServiceException>(error.Exception);
        Assert.Equal(400, exception.Code);
        Assert.Equal($"请求参数不正确:Failed to convert property value of type '{source}' to required type 'java.lang.Boolean' for property 'readStatus'; Invalid boolean value [{values}]", exception.Message);
    }

    [Fact]
    public async Task RepeatedBooleanUsesFirstValidValue()
    {
        Assert.True((await BindAsync("?readStatus=true&readStatus=x")).ReadStatus);
        Assert.Null((await BindAsync("?readStatus=&readStatus=true")).ReadStatus);
    }

    [Fact]
    public async Task FieldMarkerPrecedesBracketFallback()
    {
        Assert.False((await BindAsync("?_readStatus=&readStatus[]=true")).ReadStatus);
        Assert.False((await BindAsync("?_readStatus=x")).ReadStatus);
    }

    [Fact]
    public async Task BracketFallbackStillWorksWithoutMarker() =>
        Assert.True((await BindAsync("?readStatus[]=true")).ReadStatus);

    [Fact]
    public async Task NamePrecedesMarkerAndBracket()
    {
        Assert.True((await BindAsync("?readStatus=true&_readStatus=")).ReadStatus);
        Assert.False((await BindAsync("?readStatus=false&readStatus[]=true")).ReadStatus);
    }

    [Fact]
    public async Task FieldDefaultPrecedesMarker() =>
        Assert.True((await BindAsync("?!readStatus=true&_readStatus=")).ReadStatus);

    [Fact]
    public async Task MarkerAlsoPrecedesBracketForArrays()
    {
        Assert.Empty((await BindAsync("?_createTime=&createTime[]=2000-01-01%2000:00:00")).CreateTime ?? []);
        var bracket = (await BindAsync("?createTime[]=2000-01-01%2000:00:00&createTime[]=2000-01-02%2000:00:00")).CreateTime!;
        Assert.Equal([new DateTime(2000, 1, 1), new DateTime(2000, 1, 2)], bracket);
    }

    /// <summary>
    /// 分页条件带 <c>LocalDateTime[]</c> 的 GET 接口都要走 <see cref="FromQueryObjectAttribute"/>：ASP.NET 默认的 <c>[FromQuery]</c> 给的是
    /// 「The value '…' is not valid.」，不是 Spring 的转换文案（CodegenTablePageReqVO 曾漏标）。
    /// </summary>
    [Fact]
    public void EveryGetEndpointWithTimeRangeUsesQueryObjectBinder()
    {
        var offenders = new[] { typeof(SystemModuleType).Assembly, typeof(InfraModule).Assembly }
            .SelectMany(assembly => assembly.GetTypes())
            .Where(type => typeof(ControllerBase).IsAssignableFrom(type))
            .SelectMany(type => type.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.DeclaredOnly))
            .Where(method => method.GetCustomAttributes<HttpGetAttribute>().Any())
            .SelectMany(method => method.GetParameters().Select(parameter => (method, parameter)))
            .Where(pair => pair.parameter.GetCustomAttribute<FromQueryObjectAttribute>() is null
                && pair.parameter.ParameterType.GetProperties().Any(property =>
                    property.PropertyType == typeof(DateTime?[]) || property.PropertyType == typeof(DateOnly?[])))
            .Select(pair => $"{pair.method.DeclaringType!.Name}.{pair.method.Name}({pair.parameter.Name})")
            .ToList();
        Assert.Empty(offenders);
    }

    [Fact]
    public void CodegenTablePageUsesQueryObjectBinder()
    {
        var parameter = typeof(CodegenController).GetMethod(nameof(CodegenController.GetCodegenTablePageAsync))!.GetParameters().Single();
        Assert.NotNull(parameter.GetCustomAttribute<FromQueryObjectAttribute>());
        Assert.Equal(typeof(CodegenTablePageReqVO), parameter.ParameterType);
    }
}
