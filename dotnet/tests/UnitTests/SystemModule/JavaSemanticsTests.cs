using System.ComponentModel.DataAnnotations;
using System.Text.Json;
using Xunit;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Mail;
using Yudao.Module.System.Notify;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Sms;
using Yudao.Module.System.Tenant;

namespace Yudao.UnitTests.SystemSemantics;

/// <summary>System 模块照 Java 9be291b 修正的几处纯逻辑（不连库；涉及库的路径由 e2e 覆盖）。</summary>
public class JavaSemanticsTests
{
    /// <summary>
    /// TenantController.java:70 的 <c>:\d{1,5}</c>：Java 的 <c>\d</c> 默认只匹配 ASCII 数字，全角数字端口（U+FF10 起）不合法。
    /// </summary>
    [Fact]
    public void WebsitePatternOnlyAcceptsAsciiDigitsInPort()
    {
        var pattern = TenantController.WebsitePattern;
        Assert.True(pattern.IsValid("a.example.com"));
        Assert.True(pattern.IsValid("a.example.com:8080"));
        Assert.True(pattern.IsValid("a.example.com:1"));
        Assert.False(pattern.IsValid("a.example.com:８０８０"));
        Assert.False(pattern.IsValid("a.example.com:٨٠٨٠"));
        Assert.False(pattern.IsValid("a.example.com:123456"));
        Assert.False(pattern.IsValid("a.example.com:"));
        Assert.False(pattern.IsValid("a.example.com:8080\n"));
    }

    /// <summary>
    /// OAuth2ClientSaveReqVO.java:55 <c>List&lt;@NotEmpty @URL String&gt; redirectUris</c>：null 与空串违反 @NotEmpty，
    /// 非 URL 违反 @URL；null 元素不再在绑定阶段被拒绝，由这里的元素校验按 Java 报 400。
    /// </summary>
    [Fact]
    public void RedirectUrisAreValidatedPerElement()
    {
        static List<string?> Messages(params string?[] uris)
        {
            var vo = new OAuth2ClientSaveReqVO { RedirectUris = [.. uris] };
            return [.. vo.Validate(new ValidationContext(vo)).Select(result => result.ErrorMessage)];
        }

        Assert.Empty(Messages("https://example.com/cb"));
        Assert.Equal(["重定向的 URI 不能为空"], Messages("https://example.com/cb", null));
        Assert.Equal(["重定向的 URI 不能为空"], Messages((string?)null));
        Assert.Equal(["重定向的 URI 不能为空"], Messages(""));
        Assert.Equal(["重定向的 URI 格式不正确"], Messages("not-a-url"));
    }

    /// <summary>OAuth2 客户端的 List&lt;String&gt; 列是 JacksonTypeHandler：null 成员写成 JSON null，读回来仍是 null。</summary>
    [Fact]
    public void OAuth2ListColumnsKeepNullMembers()
    {
        var vo = new OAuth2ClientSaveReqVO { Scopes = ["a", null, "b"] };
        var text = JacksonStringList.EncodeNullable(vo.Scopes);
        Assert.Equal("[\"a\",null,\"b\"]", text);
        Assert.Equal(["a", null, "b"], JacksonStringList.Decode(text, "scopes"));
    }

    /// <summary>
    /// TenantPackageDO.java:51、RoleDO.java:75 的 Set&lt;Long&gt; + JacksonTypeHandler：null 成员写成 <c>null</c>，按 HashSet 顺序
    /// （null 的哈希为 0，排在 0 号桶）；读回来保留 null。
    /// </summary>
    [Fact]
    public void JsonLongSetWritesNullMembers()
    {
        Assert.Equal("[null]", JsonLongSet.FormatWithNulls(HashSetUtils.OrderWithNulls([null])));
        Assert.Equal("[null,1]", JsonLongSet.FormatWithNulls(HashSetUtils.OrderWithNulls([1L, null])));
        Assert.Equal("[]", JsonLongSet.FormatWithNulls([]));
        Assert.Equal("[1,3]", JsonLongSet.FormatWithNulls(HashSetUtils.OrderWithNulls([3L, 1L, 3L])));
        Assert.Equal(new long?[] { null, 1L }, JsonLongSet.ParseWithNulls("[null,1]")!);
        // 非 null 投影（授权、数据权限用）仍丢弃 null
        Assert.Equal([1L], JsonLongSet.Parse("[null,1]")!);
    }

    /// <summary>三种模板的精简列表只返回编号、名称、编码，params 列为 NULL、空串、数组时照常。</summary>
    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("[]")]
    [InlineData("[\"a\"]")]
    [InlineData("[1,null]")]
    public void TemplateSimpleListKeepsReadableRows(string? value)
    {
        var notify = NotifyTemplateSimpleRespVO.Of(new NotifyTemplateDO { Id = 1, Name = "名", Code = "c", Params = value });
        var sms = SmsTemplateSimpleRespVO.Of(new SmsTemplateDO { Id = 2, Name = "名", Code = "c", Params = value });
        var mail = MailTemplateSimpleRespVO.Of(new MailTemplateDO { Id = 3, Name = "名", Code = "c", Params = value });
        Assert.Equal((1L, "名", "c"), (notify.Id, notify.Name, notify.Code));
        Assert.Equal((2L, "名", "c"), (sms.Id, sms.Name, sms.Code));
        Assert.Equal((3L, "名", "c"), (mail.Id, mail.Name, mail.Code));
    }

    /// <summary>Java 读整行：params 列不是字符串数组时整个精简列表失败（三个 Mapper 的 selectListByStatus 实跑）。</summary>
    [Theory]
    [InlineData("[{}]")]
    [InlineData("{\"a\":1}")]
    [InlineData("x")]
    public void TemplateSimpleListFailsOnUnreadableParams(string value)
    {
        Action[] reads =
        [
            () => NotifyTemplateSimpleRespVO.Of(new NotifyTemplateDO { Params = value }),
            () => SmsTemplateSimpleRespVO.Of(new SmsTemplateDO { Params = value }),
            () => MailTemplateSimpleRespVO.Of(new MailTemplateDO { Params = value }),
        ];
        Assert.All(reads, read => Assert.True(Record.Exception(read) is InvalidOperationException or JsonException));
    }

    /// <summary>
    /// Java 在 MySQL 上显式写入负数主键：INSERT 成功后回填生成键越界，系统异常；非负数不受影响（0 走自增，不会到这里）。
    /// </summary>
    [Fact]
    public void NegativeExplicitIdFailsAfterInsert()
    {
        Assert.Throws<InvalidOperationException>(() => TenantQueries.ThrowIfGeneratedKeyOverflows(-1));
        Assert.Throws<InvalidOperationException>(() => TenantQueries.ThrowIfGeneratedKeyOverflows(long.MinValue));
        TenantQueries.ThrowIfGeneratedKeyOverflows(0);
        TenantQueries.ThrowIfGeneratedKeyOverflows(1);
        TenantQueries.ThrowIfGeneratedKeyOverflows(long.MaxValue);
    }
}
