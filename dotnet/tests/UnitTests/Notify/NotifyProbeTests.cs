using System.Text;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Notify;

namespace Yudao.UnitTests.Notify;

/// <summary>
/// 站内信发送的各步与 Java 实跑对照（用例转写自 Go <c>system/notify/probe_test.go</c>，由 NotifyProbe 在 Jackson 2.21.4、
/// hutool-all 5.8.48、JDK 17 上生成）：请求体里 templateParams 的读取与报错、模板内容的参数名、参数缺失校验、StrUtil.format
/// 的结果、写库的 JSON 与读回后响应的 JSON。
/// </summary>
public class NotifyProbeTests
{
    /// <summary>result 为 ok、null（templateParams 为 null）或 Java 的错误文案；missing 是第一个缺失的参数名（空串表示没有）。</summary>
    public sealed record ProbeCase(string Content, string Body, string Result, string[] Params, string Missing, string Formatted,
        string Stored, string Response, bool KnownDouble);

    private static readonly ProbeCase[] Cases =
    [
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"张三\",\"id\":1,\"amount\":9.5}}", "ok", ["name", "id", "amount"], "", "你好 张三，订单 1 金额 9.5", "{\"name\":\"张三\",\"id\":1,\"amount\":9.5}", "{\"name\":\"张三\",\"id\":1,\"amount\":9.5}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":9007199254740991,\"name\":\"a\",\"amount\":-9007199254740991}}", "ok", ["name", "id", "amount"], "", "你好 a，订单 9007199254740991 金额 -9007199254740991", "{\"id\":\"9007199254740991\",\"name\":\"a\",\"amount\":\"-9007199254740991\"}", "{\"id\":\"9007199254740991\",\"name\":\"a\",\"amount\":\"-9007199254740991\"}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":9007199254740990,\"name\":\"a\",\"amount\":-9007199254740990}}", "ok", ["name", "id", "amount"], "", "你好 a，订单 9007199254740990 金额 -9007199254740990", "{\"id\":9007199254740990,\"name\":\"a\",\"amount\":-9007199254740990}", "{\"id\":9007199254740990,\"name\":\"a\",\"amount\":-9007199254740990}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":2147483648,\"name\":\"a\",\"amount\":-2147483649}}", "ok", ["name", "id", "amount"], "", "你好 a，订单 2147483648 金额 -2147483649", "{\"id\":2147483648,\"name\":\"a\",\"amount\":-2147483649}", "{\"id\":2147483648,\"name\":\"a\",\"amount\":-2147483649}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":9223372036854775807,\"name\":\"a\",\"amount\":9223372036854775808}}", "ok", ["name", "id", "amount"], "", "你好 a，订单 9223372036854775807 金额 9223372036854775808", "{\"id\":\"9223372036854775807\",\"name\":\"a\",\"amount\":9223372036854775808}", "{\"id\":\"9223372036854775807\",\"name\":\"a\",\"amount\":9223372036854775808}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":-0,\"name\":-0.0,\"amount\":1e23}}", "ok", ["name", "id", "amount"], "", "你好 -0.0，订单 0 金额 9.999999999999999E22", "{\"id\":0,\"name\":-0.0,\"amount\":9.999999999999999E22}", "{\"id\":0,\"name\":-0.0,\"amount\":9.999999999999999E22}", true),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":1E400,\"name\":-1e400,\"amount\":1.0}}", "ok", ["name", "id", "amount"], "", "你好 -Infinity，订单 Infinity 金额 1.0", "{\"id\":\"Infinity\",\"name\":\"-Infinity\",\"amount\":1.0}", "{\"id\":\"Infinity\",\"name\":\"-Infinity\",\"amount\":1.0}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":0.001,\"name\":0.0001,\"amount\":10000000.0}}", "ok", ["name", "id", "amount"], "", "你好 1.0E-4，订单 0.001 金额 1.0E7", "{\"id\":0.001,\"name\":1.0E-4,\"amount\":1.0E7}", "{\"id\":0.001,\"name\":1.0E-4,\"amount\":1.0E7}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":1.5e-7,\"name\":123456789012345678901234567890.5,\"amount\":4.9e-324}}", "ok", ["name", "id", "amount"], "", "你好 1.2345678901234568E29，订单 1.5E-7 金额 4.9E-324", "{\"id\":1.5E-7,\"name\":1.2345678901234568E29,\"amount\":4.9E-324}", "{\"id\":1.5E-7,\"name\":1.2345678901234568E29,\"amount\":4.9E-324}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":true,\"name\":false,\"amount\":\"x\"}}", "ok", ["name", "id", "amount"], "", "你好 false，订单 true 金额 x", "{\"id\":true,\"name\":false,\"amount\":\"x\"}", "{\"id\":true,\"name\":false,\"amount\":\"x\"}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":{\"a\":1,\"b\":[1,\"x\",null,{\"c\":2.5}]},\"name\":[],\"amount\":{}}}", "ok", ["name", "id", "amount"], "", "你好 []，订单 {a=1, b=[1, x, null, {c=2.5}]} 金额 {}", "{\"id\":{\"a\":1,\"b\":[1,\"x\",null,{\"c\":2.5}]},\"name\":[],\"amount\":{}}", "{\"id\":{\"a\":1,\"b\":[1,\"x\",null,{\"c\":2.5}]},\"name\":[],\"amount\":{}}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"id\":null,\"name\":\"a\",\"amount\":1}}", "ok", ["name", "id", "amount"], "id", "你好 a，订单 {id} 金额 1", "{\"id\":null,\"name\":\"a\",\"amount\":1}", "{\"id\":null,\"name\":\"a\",\"amount\":1}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"a\",\"amount\":1}}", "ok", ["name", "id", "amount"], "id", "你好 a，订单 {id} 金额 1", "{\"name\":\"a\",\"amount\":1}", "{\"name\":\"a\",\"amount\":1}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"a\",\"id\":1,\"name\":\"b\",\"amount\":2}}", "ok", ["name", "id", "amount"], "", "你好 b，订单 1 金额 2", "{\"name\":\"b\",\"id\":1,\"amount\":2}", "{\"name\":\"b\",\"id\":1,\"amount\":2}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"{id}\",\"id\":\"{amount}\",\"amount\":\"$\"}}", "ok", ["name", "id", "amount"], "", "你好 $，订单 $ 金额 $", "{\"name\":\"{id}\",\"id\":\"{amount}\",\"amount\":\"$\"}", "{\"name\":\"{id}\",\"id\":\"{amount}\",\"amount\":\"$\"}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"amount\":\"{name}\",\"id\":\"{name}\",\"name\":\"N\"}}", "ok", ["name", "id", "amount"], "", "你好 N，订单 N 金额 N", "{\"amount\":\"{name}\",\"id\":\"{name}\",\"name\":\"N\"}", "{\"amount\":\"{name}\",\"id\":\"{name}\",\"name\":\"N\"}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"\\u0000\\u001f\\\"\\\\/\\u2028\\ud83d\\ude00\",\"id\":\"\\t\",\"amount\":\"\\u007f\"}}", "ok", ["name", "id", "amount"], "", "你好 \u0000\u001F\"\\/\u2028😀，订单 \u0009 金额 \u007F", "{\"name\":\"\\u0000\\u001F\\\"\\\\/\u2028😀\",\"id\":\"\\t\",\"amount\":\"\u007F\"}", "{\"name\":\"\\u0000\\u001F\\\"\\\\/\u2028😀\",\"id\":\"\\t\",\"amount\":\"\u007F\"}", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":null}", "null", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{}", "null", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":\"\"}", "请求参数类型错误:", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":\"  \"}", "请求参数类型错误:", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":\"x\"}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":[]}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":[1]}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":1}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":1.5}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":true}", "请求参数类型错误:templateParams", ["name", "id", "amount"], "", "", "", "", false),
        new("你好 {name}，订单 {id} 金额 {amount}", "{\"templateParams\":{\"name\":\"a\",\"id\":1,\"amount\":1,\"extra\":\"e\",\"{name}\":\"k\"}}", "ok", ["name", "id", "amount"], "", "你好 a，订单 1 金额 1", "{\"name\":\"a\",\"id\":1,\"amount\":1,\"extra\":\"e\",\"{name}\":\"k\"}", "{\"name\":\"a\",\"id\":1,\"amount\":1,\"extra\":\"e\",\"{name}\":\"k\"}", false),
        new("{a}{b}{a}", "{\"templateParams\":{\"a\":\"1\",\"b\":\"2\"}}", "ok", ["a", "b", "a"], "", "121", "{\"a\":\"1\",\"b\":\"2\"}", "{\"a\":\"1\",\"b\":\"2\"}", false),
        new("{a}{b}", "{\"templateParams\":{\"b\":\"{a}\",\"a\":\"X\"}}", "ok", ["a", "b"], "", "XX", "{\"b\":\"{a}\",\"a\":\"X\"}", "{\"b\":\"{a}\",\"a\":\"X\"}", false),
        new("{}{a}", "{\"templateParams\":{\"a\":\"1\",\"\":\"E\"}}", "ok", ["", "a"], "", "E1", "{\"a\":\"1\",\"\":\"E\"}", "{\"a\":\"1\",\"\":\"E\"}", false),
        new("{{a}}", "{\"templateParams\":{\"a\":\"1\",\"{a\":\"Z\"}}", "ok", ["{a"], "", "{1}", "{\"a\":\"1\",\"{a\":\"Z\"}", "{\"a\":\"1\",\"{a\":\"Z\"}", false),
        new("{a\u000Ab}{c}", "{\"templateParams\":{\"c\":\"1\",\"a\\nb\":\"2\"}}", "ok", ["c"], "", "21", "{\"c\":\"1\",\"a\\nb\":\"2\"}", "{\"c\":\"1\",\"a\\nb\":\"2\"}", false),
        new("{a\u2028b}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u2028b}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u0085b}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u0085b}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u000Db}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u000Db}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u2029}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u2029}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u2028b}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u2028b}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u2029b}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u2029b}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u0009b}{c}", "{\"templateParams\":{\"c\":\"1\",\"a\\tb\":\"T\"}}", "ok", ["a\u0009b", "c"], "", "T1", "{\"c\":\"1\",\"a\\tb\":\"T\"}", "{\"c\":\"1\",\"a\\tb\":\"T\"}", false),
        new("{a\u000Bb}{\u000Ac}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["a\u000Bb"], "a\u000Bb", "{a\u000Bb}{\u000Ac}", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{a\u000D\u000Ab}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{a\u000D\u000Ab}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{\u000A}{c}", "{\"templateParams\":{\"c\":\"1\"}}", "ok", ["c"], "", "{\u000A}1", "{\"c\":\"1\"}", "{\"c\":\"1\"}", false),
        new("{{x}", "{\"templateParams\":{\"{x\":\"1\",\"x\":\"2\"}}", "ok", ["{x"], "", "1", "{\"{x\":\"1\",\"x\":\"2\"}", "{\"{x\":\"1\",\"x\":\"2\"}", false),
        new("{ a }", "{\"templateParams\":{\" a \":\"s\"}}", "ok", [" a "], "", "s", "{\" a \":\"s\"}", "{\" a \":\"s\"}", false),
        new("{😀}", "{\"templateParams\":{\"😀\":\"e\"}}", "ok", ["😀"], "", "e", "{\"😀\":\"e\"}", "{\"😀\":\"e\"}", false),
        new("\\{a}", "{\"templateParams\":{\"a\":\"1\"}}", "ok", ["a"], "", "\\1", "{\"a\":\"1\"}", "{\"a\":\"1\"}", false),
        new("{a}", "{\"templateParams\":{\"a\":\"$1\\\\\"}}", "ok", ["a"], "", "$1\\", "{\"a\":\"$1\\\\\"}", "{\"a\":\"$1\\\\\"}", false),
        new("无参数", "{\"templateParams\":{\"a\":\"1\"}}", "ok", [], "", "无参数", "{\"a\":\"1\"}", "{\"a\":\"1\"}", false),
        new("无参数", "{\"templateParams\":null}", "null", [], "", "", "", "", false),
        new("{a}", "{\"templateParams\":{\"a\":1.0E7}}", "ok", ["a"], "", "1.0E7", "{\"a\":1.0E7}", "{\"a\":1.0E7}", false),
        new("{a}", "{\"templateParams\":{\"a\":12345678.9}}", "ok", ["a"], "", "1.23456789E7", "{\"a\":1.23456789E7}", "{\"a\":1.23456789E7}", false),
        new("{a}", "{\"templateParams\":{\"a\":0.1}}", "ok", ["a"], "", "0.1", "{\"a\":0.1}", "{\"a\":0.1}", false),
        new("{a}", "{\"templateParams\":{\"a\":100}}", "ok", ["a"], "", "100", "{\"a\":100}", "{\"a\":100}", false),
        new("{a}", "{\"templateParams\":{\"a\":[[1,2],{\"k\":null}]}}", "ok", ["a"], "", "[[1, 2], {k=null}]", "{\"a\":[[1,2],{\"k\":null}]}", "{\"a\":[[1,2],{\"k\":null}]}", false),
    ];

    public static TheoryData<int> CaseIndexes()
    {
        var data = new TheoryData<int>();
        for (var i = 0; i < Cases.Length; i++)
        {
            data.Add(i);
        }
        return data;
    }

    [Theory]
    [MemberData(nameof(CaseIndexes))]
    public void SendMatchesJava(int index)
    {
        var item = Cases[index];
        Assert.Equal(item.Params, NotifyTemplateParams.Parse(item.Content));
        NotifyTemplateSendReqVO request;
        try
        {
            request = (NotifyTemplateSendReqVO)JavaJsonBody.Read(typeof(NotifyTemplateSendReqVO), Encoding.UTF8.GetBytes(item.Body));
        }
        catch (ServiceException exception) when (item.Result is not ("ok" or "null"))
        {
            Assert.Equal(item.Result, exception.Message);
            return;
        }
        Assert.True(item.Result is "ok" or "null", $"期望报错：{item.Result}");
        if (item.Result == "null")
        {
            Assert.Null(request.TemplateParams);
            return;
        }
        var templateParams = request.TemplateParams!;
        var missing = item.Params.FirstOrDefault(key => templateParams.Get(key).IsNull) ?? "";
        Assert.Equal(item.Missing, missing);
        if (item.KnownDouble)
        {
            // 1e23：JDK 17 Double#toString 不是最短十进制（dotnet/AGENTS.md 第 13 节 API 日志一条同此）
            return;
        }
        Assert.Equal(item.Formatted, NotifyTemplateParams.Format(item.Content, templateParams));
        var stored = templateParams.ToJson();
        Assert.Equal(item.Stored, stored);
        Assert.Equal(item.Response, NotifyTemplateParams.DecodeTemplateParams(stored)!.ToJson());
    }

    [Fact]
    public void EncodeParams()
    {
        Assert.Equal("[\"a\",\"b\\\"c\",\" \\t\"]", NotifyTemplateParams.Encode(["a", "b\"c", " \t"]));
        Assert.Equal("[]", NotifyTemplateParams.Encode([]));
    }

    /// <summary>
    /// params 列按 Jackson <c>List&lt;String&gt;</c> 读取（Go output/go/jackson-list-string 实跑）：数字取原文、布尔转文本、null 保留，
    /// 对象与数组报错；空白按 Character.isWhitespace（U+001C 算空白，U+00A0 不算）；第一个根值之后的文本忽略。
    /// </summary>
    [Theory]
    [InlineData("[\"a\",\"b\\\"c\",\" \\t\"]", "a|b\"c| \t")]
    [InlineData("[1,true,null]", "1|true|<null>")]
    [InlineData("[1.0,false,\"x\"]", "1.0|false|x")]
    [InlineData(" [ 1E5 , -0 ,12345678901234567890] ", "1E5|-0|12345678901234567890")]
    [InlineData("[]", "")]
    [InlineData("null", "<none>")]
    [InlineData("", "<none>")]
    [InlineData("  \t\n", "<none>")]
    [InlineData("\u001c", "<none>")]
    [InlineData("[{}]", "<error>")]
    [InlineData("[[1]]", "<error>")]
    [InlineData("{\"a\":1}", "<error>")]
    [InlineData("\u00a0", "<error>")]
    [InlineData("[\"a\"] ignored", "a")]
    [InlineData("[\"a\"] [\"b\"]", "a")]
    [InlineData("[7, true, null] trailing", "7|true|<null>")]
    [InlineData("[1.50]{", "1.50")]
    [InlineData("null x", "<none>")]
    [InlineData("[{}] [\"a\"]", "<error>")]
    public void DecodeParams(string column, string expected)
    {
        string actual;
        try
        {
            var names = NotifyTemplateParams.Decode(column);
            actual = names is null ? "<none>" : string.Join("|", names.Select(name => name ?? "<null>"));
        }
        catch (Exception exception) when (exception is InvalidOperationException or System.Text.Json.JsonException)
        {
            actual = "<error>";
        }
        Assert.Equal(expected, actual);
    }

    /// <summary>嵌套上限同 Jackson StreamReadConstraints 的 1000 层（根对象算第 1 层），超出按系统异常（JsonException）。</summary>
    [Fact]
    public void NestingLimit()
    {
        static string Body(int arrays) =>
            "{\"templateParams\":{\"a\":" + new string('[', arrays) + new string(']', arrays) + "}}";

        var request = (NotifyTemplateSendReqVO)JavaJsonBody.Read(typeof(NotifyTemplateSendReqVO), Encoding.UTF8.GetBytes(Body(998)));
        Assert.Equal(JavaJsonKind.Array, request.TemplateParams!.Get("a").Kind);
        Assert.ThrowsAny<System.Text.Json.JsonException>(() =>
            JavaJsonBody.Read(typeof(NotifyTemplateSendReqVO), Encoding.UTF8.GetBytes(Body(999))));
    }

    /// <summary>字符串里落单的代理项转义：System.Text.Json 拒绝读取，按系统异常（Java 留下落单的代理项，见第 13 节）。</summary>
    [Fact]
    public void LoneSurrogateIsRejected()
    {
        var body = Encoding.UTF8.GetBytes("{\"templateParams\":{\"a\":\"\\ud800\"}}");
        Assert.ThrowsAny<InvalidOperationException>(() => JavaJsonBody.Read(typeof(NotifyTemplateSendReqVO), body));
    }

    [Fact]
    public void DecodeTemplateParamsRequiresObject()
    {
        Assert.Null(NotifyTemplateParams.DecodeTemplateParams(null));
        Assert.Null(NotifyTemplateParams.DecodeTemplateParams(" "));
        Assert.Null(NotifyTemplateParams.DecodeTemplateParams("null"));
        Assert.Equal("{\"a\":[1,{\"b\":null}]}", NotifyTemplateParams.DecodeTemplateParams("{\"a\":[1,{\"b\":null}]} x")!.ToJson());
        Assert.Equal("system_notify_message.template_params 不是 JSON 对象",
            Assert.Throws<InvalidOperationException>(() => NotifyTemplateParams.DecodeTemplateParams("[1]")).Message);
        Assert.Equal("system_mail_log.template_params 不是 JSON 对象",
            Assert.Throws<InvalidOperationException>(() => NotifyTemplateParams.DecodeTemplateParams("1", "system_mail_log.template_params")).Message);
    }
}
