using System.Text;
using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.ApiLog;

namespace Yudao.UnitTests.ApiLog;

/// <summary>
/// API 日志的请求参数脱敏、参数表顺序与截断。脱敏用例取自 Go <c>TestSanitizeJSONMatchesJackson</c>（Go 已对照 Jackson 2.21.4 实跑）。
/// </summary>
public class ApiLogTests
{
    [Theory]
    [InlineData("", null, null)]
    [InlineData(" ", null, null)]
    [InlineData("null", null, "null")]
    [InlineData("true", null, "true")]
    [InlineData("1", null, "1")]
    [InlineData("\"abc\"", null, "\"abc\"")]
    [InlineData("{}", null, "{}")]
    [InlineData("[]", null, "[]")]
    [InlineData("{\"a\":1,\"b\":\"x\"}", null, "{\"a\":1,\"b\":\"x\"}")]
    [InlineData("{ \"a\" : 1 , \"b\" : [ 1 , 2 ] }", null, "{\"a\":1,\"b\":[1,2]}")]
    [InlineData("{\"password\":\"p\",\"name\":\"n\"}", null, "{\"name\":\"n\"}")]
    [InlineData("{\"a\":1}xyz", null, "{\"a\":1}")]
    [InlineData("{\"a\":1} {\"b\":2}", null, "{\"a\":1}")]
    [InlineData("{\"a\":1", null, null)]
    [InlineData("{a:1}", null, null)]
    [InlineData("{'a':1}", null, null)]
    [InlineData("[1,2,]", null, null)]
    [InlineData("{\"a\":1,}", null, null)]
    [InlineData("{\"a\":1,\"a\":2}", null, "{\"a\":2}")]
    [InlineData("{\"a\":1,\"b\":2,\"a\":3}", null, "{\"a\":3,\"b\":2}")]
    [InlineData("{\"a\":{\"x\":1},\"a\":[2]}", null, "{\"a\":[2]}")]
    [InlineData("{\"n\":1.0}", null, "{\"n\":1.0}")]
    [InlineData("{\"n\":1.10}", null, "{\"n\":1.1}")]
    [InlineData("{\"n\":0.1}", null, "{\"n\":0.1}")]
    [InlineData("{\"n\":1e2}", null, "{\"n\":100.0}")]
    [InlineData("{\"n\":1E-5}", null, "{\"n\":1.0E-5}")]
    [InlineData("{\"n\":12345678.9}", null, "{\"n\":1.23456789E7}")]
    [InlineData("{\"n\":1234567.0}", null, "{\"n\":1234567.0}")]
    [InlineData("{\"n\":0.001}", null, "{\"n\":0.001}")]
    [InlineData("{\"n\":0.0001}", null, "{\"n\":1.0E-4}")]
    [InlineData("{\"n\":-0.0}", null, "{\"n\":-0.0}")]
    [InlineData("{\"n\":-0}", null, "{\"n\":0}")]
    [InlineData("{\"n\":1e400}", null, "{\"n\":\"Infinity\"}")]
    [InlineData("{\"n\":-1e400}", null, "{\"n\":\"-Infinity\"}")]
    [InlineData("{\"n\":4.9e-325}", null, "{\"n\":0.0}")]
    [InlineData("{\"n\":123456789012345678901234567890}", null, "{\"n\":123456789012345678901234567890}")]
    [InlineData("{\"n\":01}", null, null)]
    [InlineData("{\"n\":+1}", null, null)]
    [InlineData("{\"n\":.5}", null, null)]
    [InlineData("{\"n\":1.}", null, null)]
    [InlineData("{\"n\":NaN}", null, null)]
    [InlineData("{\"n\":0.30000000000000004}", null, "{\"n\":0.30000000000000004}")]
    [InlineData("{\"n\":2e-3}", null, "{\"n\":0.002}")]
    [InlineData("{\"n\":1e7}", null, "{\"n\":1.0E7}")]
    [InlineData("{\"n\":100.0e0}", null, "{\"n\":100.0}")]
    [InlineData("{\"n\":1.7976931348623157e308}", null, "{\"n\":1.7976931348623157E308}")]
    [InlineData("{\"n\":5e-324}", null, "{\"n\":4.9E-324}")]
    [InlineData("{\"n\":1e22}", null, "{\"n\":1.0E22}")]
    [InlineData("{\"n\":2.2250738585072014E-308}", null, "{\"n\":2.2250738585072014E-308}")]
    [InlineData("{\"n\":123e-20}", null, "{\"n\":1.23E-18}")]
    [InlineData("{\"s\":\"中文\\u4e2d\\/<>&'\"}", null, "{\"s\":\"中文中/<>&'\"}")]
    [InlineData("{\"s\":\"\\u0000\\u001f\\u007f\\b\\f\\n\\r\\t\"}", null, "{\"s\":\"\\u0000\\u001F\u007f\\b\\f\\n\\r\\t\"}")]
    [InlineData("{\"s\":\"\\ud83d\\ude00\"}", null, "{\"s\":\"😀\"}")]
    [InlineData("{\"s\":\"\\ud800\"}", null, "{\"s\":\"?\"}")]
    [InlineData("{\"s\":\"\u0001\"}", null, null)]
    [InlineData("{\"s\":\"a\tb\"}", null, null)]
    [InlineData("\uFEFF{\"a\":1}", null, null)]
    [InlineData("{\"a\":null,\"b\":[null,{\"token\":1}]}", null, "{\"a\":null,\"b\":[null,{}]}")]
    [InlineData("[{\"password\":1},{\"x\":{\"accessToken\":2}}]", null, "[{},{\"x\":{}}]")]
    [InlineData("{\"code\":\"c\",\"x\":1}", null, "{\"code\":\"c\",\"x\":1}")]
    [InlineData("  \n{\"a\":1}\n  ", null, "{\"a\":1}")]
    [InlineData("{\"\":1}", null, "{\"\":1}")]
    [InlineData("{\"a\\\"b\":1}", null, "{\"a\\\"b\":1}")]
    [InlineData("/* c */{\"a\":1}", null, null)]
    [InlineData("{\"a\":1}//c", null, "{\"a\":1}")]
    [InlineData("{\"a\":tru}", null, null)]
    [InlineData("{\"a\":True}", null, null)]
    [InlineData("\"\\x\"", null, null)]
    [InlineData("{\"all\":[\"password\",\"token\"],\"password\":{\"password\":1}}", null, "{\"all\":[\"password\",\"token\"]}")]
    [InlineData("{\"code\":\"c\",\"x\":{\"code\":1}}", "code", "{\"x\":{}}")]
    [InlineData("{\"a\":1,\"b\":2}", "a,b", "{}")]
    public void SanitizeMatchesJackson(string body, string? extra, string? expected) =>
        Assert.Equal(expected, JacksonSanitizer.Sanitize(Encoding.UTF8.GetBytes(body), extra?.Split(',')));

    [Fact]
    public void InvalidUtf8BecomesReplacement()
    {
        byte[] twoInvalid = [.. "{\"a\":\""u8, 0xFF, 0xFE, .. "\"}"u8];
        byte[] truncated = [.. "{\"a\":\""u8, 0xC3, .. "\"}"u8];
        Assert.Equal("{\"a\":\"\uFFFD\uFFFD\"}", JacksonSanitizer.Sanitize(twoInvalid, null));
        Assert.Equal("{\"a\":\"\uFFFD\"}", JacksonSanitizer.Sanitize(truncated, null));
        Assert.Null(JacksonSanitizer.Sanitize(null, null));
    }

    [Fact]
    public void DeepNestingFails()
    {
        var deep = new string('[', 1001) + new string(']', 1001);
        var ok = new string('[', 1000) + new string(']', 1000);
        Assert.Null(JacksonSanitizer.Sanitize(Encoding.UTF8.GetBytes(deep), null));
        Assert.Equal(ok, JacksonSanitizer.Sanitize(Encoding.UTF8.GetBytes(ok), null));
    }

    [Fact]
    public void ParamMapFollowsJavaHashMapOrder()
    {
        // "a"(97) 在 1 号桶、"b"(98) 在 2 号桶；"pageNo"、"pageSize" 按 String#hashCode 扰动后的桶序
        var map = new ParamMap([("b", ["2"]), ("a", ["1", "3"]), ("password", ["x"])]);
        Assert.Equal("{\"a\":\"1,3\",\"b\":\"2\"}", map.ToJson(null));
        Assert.False(map.IsEmpty);
        Assert.Equal(97u, ParamMap.JavaStringHash("a"));
        Assert.Equal((uint)"pageNo".Aggregate(0, (h, c) => unchecked((31 * h) + c)), ParamMap.JavaStringHash("pageNo"));
        var names = Enumerable.Range(0, 13).Select(i => "k" + i).ToList();
        var ordered = ParamMap.JavaHashMapOrder(names);
        // 13 个键超过 16×0.75，容量翻倍到 32；同桶保持插入顺序
        Assert.Equal(13, ordered.Count);
        var buckets = ordered.Select(name => { var h = ParamMap.JavaStringHash(name); return (h ^ (h >> 16)) & 31u; }).ToList();
        Assert.Equal(buckets.OrderBy(b => b), buckets);
    }

    [Fact]
    public void RequestParamsShape()
    {
        var query = new ParamMap([("id", ["1"])]);
        var body = "{\"name\":\"n\",\"password\":\"p\"}"u8.ToArray();
        Assert.Equal("{\"query\":\"{\\\"id\\\":\\\"1\\\"}\",\"body\":\"{\\\"name\\\":\\\"n\\\"}\"}",
            ApiLogParams.AccessRequestParams(query, body, null));
        Assert.Equal("{\"query\":null,\"body\":null}", ApiLogParams.AccessRequestParams(ParamMap.Empty, null, null));
        Assert.Equal("{\"query\":{},\"body\":null}", ApiLogParams.ErrorRequestParams(ParamMap.Empty, null, null));
        Assert.Equal("{\"query\":{\"id\":\"1\"},\"body\":\"{\\\"name\\\":\\\"n\\\"}\"}", ApiLogParams.ErrorRequestParams(query, body, null));
        // 参数表只有敏感键时仍按非空处理（先判空再脱敏）
        Assert.Equal("{\"query\":\"{}\",\"body\":null}", ApiLogParams.AccessRequestParams(new ParamMap([("token", ["t"])]), null, null));
    }

    [Fact]
    public void MaxLengthCountsUtf16Units()
    {
        Assert.Equal("abcde", ApiLogBounds.MaxLength("abcde", 8));
        Assert.Equal("abcde...", ApiLogBounds.MaxLength("abcdef", 8));
        // 截断处落单的高位代理记为 ?
        Assert.Equal("ab?...", ApiLogBounds.MaxLength("ab😀cd", 6));
    }

    [Fact]
    public void BoundKeepsMySqlOutcome()
    {
        Assert.Equal("abc", ApiLogBounds.BoundChars("abc", 3));
        Assert.Equal("abc", ApiLogBounds.BoundChars("abc  \t", 3));
        Assert.Equal("abcx", ApiLogBounds.BoundChars("abc  x y", 3));
        Assert.Equal("a😀b", ApiLogBounds.BoundChars("a😀b", 3));
        Assert.Equal("中文", ApiLogBounds.BoundBytes("中文", 6));
        Assert.Equal("中", ApiLogBounds.BoundBytes("中   ", 3));
        Assert.Equal("中文", ApiLogBounds.BoundBytes("中文字", 4));
    }

    [Fact]
    public void RoutesFromJava()
    {
        var route = ApiLogRoutes.Lookup("GET", "/admin-api/infra/api-access-log/page");
        Assert.NotNull(route);
        Assert.Equal("管理后台 - API 访问日志", route.Module);
        Assert.Equal("获得API 访问日志分页", route.Name);
        Assert.Equal(1, ApiLogRoutes.OperateTypeOf(route, "GET"));
        Assert.Equal(5, ApiLogRoutes.OperateTypeOf(ApiLogRoutes.Lookup("GET", "/admin-api/system/tenant/export-excel")!, "GET"));
        Assert.Equal(0, ApiLogRoutes.OperateTypeOf(route, "PATCH"));
        Assert.True(ApiLogRoutes.Lookup("GET", "/admin-api/system/notify-message/get-unread-count")!.Disabled);
        Assert.Equal(["value"], ApiLogRoutes.Lookup("POST", "/admin-api/infra/config/create")!.SanitizeKeys!);
        Assert.NotNull(ApiLogRoutes.Lookup("HEAD", "/admin-api/infra/config/page"));
        Assert.Null(ApiLogRoutes.Lookup("GET", "/admin-api/not-exists"));
        Assert.Equal(333, ApiRoutes.All.Count);
        Assert.Equal(["value"], ApiLogRoutes.FamilySanitizeKeys("GET", null, "//admin-api/infra/config/./create/")!);
        Assert.Null(ApiLogRoutes.FamilySanitizeKeys("GET", "/admin-api/infra/config/page", "/admin-api/infra/config/page"));
    }

    /// <summary>不在 Java 路由表里的控制器：模块、操作名来自标签与摘要，方法上的 [ApiAccessLog] 优先于类上的。</summary>
    [Fact]
    public void RoutesFromMetadata()
    {
        var route = ApiLogRoutes.FromMetadata(new EndpointMetadataCollection(
            new TagsAttribute("管理后台 - 演示"), new ApiAccessLogAttribute { Enable = false },
            new EndpointSummaryAttribute("导出演示 Excel"), new ApiAccessLogAttribute { OperateType = OperateType.Export, SanitizeKeys = ["mobile"] }));
        Assert.Equal(("管理后台 - 演示", "导出演示 Excel", false, false), (route.Module, route.Name, route.Disabled, route.RequestDisabled));
        Assert.Equal(OperateType.Export, ApiLogRoutes.OperateTypeOf(route, "GET"));
        Assert.Equal(["mobile"], route.SanitizeKeys!);
        route = ApiLogRoutes.FromMetadata(new EndpointMetadataCollection(new ApiAccessLogAttribute { Enable = false, RequestEnable = false }));
        Assert.Equal((true, true), (route.Disabled, route.RequestDisabled));
        route = ApiLogRoutes.FromMetadata(EndpointMetadataCollection.Empty);
        Assert.Equal(("", "", OperateType.Update), (route.Module, route.Name, ApiLogRoutes.OperateTypeOf(route, "PUT")));
    }

    [Fact]
    public void ExceptionColumns()
    {
        ApiErrorLogRecord record;
        try
        {
            ThrowNested();
            return;
        }
        catch (InvalidOperationException exception)
        {
            record = ApiLogExceptions.Fill(new ApiErrorLogRecord(), exception);
        }
        Assert.Equal("System.InvalidOperationException", record.ExceptionName);
        // 安全摘要：只有类型，不带消息原文（家族防御取舍，见 dotnet/AGENTS.md 第 13 节）
        Assert.Equal("InvalidOperationException", record.ExceptionMessage);
        Assert.Equal("FormatException", record.ExceptionRootCauseMessage);
        Assert.StartsWith("System.InvalidOperationException\n   at ", record.ExceptionStackTrace, StringComparison.Ordinal);
        Assert.DoesNotContain("outer", record.ExceptionStackTrace, StringComparison.Ordinal);
        Assert.Equal(typeof(ApiLogTests).FullName, record.ExceptionClassName);
        Assert.Equal(nameof(ThrowNested), record.ExceptionMethodName);
    }

    private static void ThrowNested() =>
        throw new InvalidOperationException("outer", new FormatException("inner"));
}
