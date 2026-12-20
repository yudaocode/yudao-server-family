using System.ComponentModel.DataAnnotations;
using Xunit;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Social;
using Yudao.Server;

namespace Yudao.UnitTests.Social;

/// <summary>社交服务的纯函数部分、请求校验与响应转换（用例同 Go <c>social/social_test.go</c>）。</summary>
public class SocialServiceTests
{
    /// <summary>指纹随凭据变化，不随名称、状态变化；字段按长度前缀拼接，挪动边界不会撞上。</summary>
    [Fact]
    public void ClientFingerprint()
    {
        var fingerprint = SocialService.ClientFingerprint(1, "id", "secret", null, null);
        Assert.Equal(64, fingerprint.Length);
        Assert.DoesNotContain("secret", fingerprint, StringComparison.Ordinal);
        foreach (var changed in new[]
                 {
                     SocialService.ClientFingerprint(2, "id", "secret", null, null),
                     SocialService.ClientFingerprint(1, "id2", "secret", null, null),
                     SocialService.ClientFingerprint(1, "id", "secret2", null, null),
                     SocialService.ClientFingerprint(1, "id", "secret", "1", null),
                     SocialService.ClientFingerprint(1, "id", "secret", null, "k"),
                     SocialService.ClientFingerprint(1, "ids", "ecret", null, null),
                 })
        {
            Assert.NotEqual(fingerprint, changed);
        }
        // null 与空串同为空字段（与 Go deref 一致）
        Assert.Equal(fingerprint, SocialService.ClientFingerprint(1, "id", "secret", "", ""));
    }

    /// <summary>接续记录的键按租户、用户类型、平台区分，授权码与 state 只以摘要出现；拼接边界不同的两组得到不同的键。</summary>
    [Fact]
    public void ContinuationKey()
    {
        var key = SocialService.ContinuationKey(1, 2, 20, "code-x", "state-y");
        Assert.StartsWith("social_auth_continuation:1:2:20:", key, StringComparison.Ordinal);
        Assert.DoesNotContain("code-x", key, StringComparison.Ordinal);
        Assert.DoesNotContain("state-y", key, StringComparison.Ordinal);
        foreach (var other in new[]
                 {
                     SocialService.ContinuationKey(2, 2, 20, "code-x", "state-y"),
                     SocialService.ContinuationKey(1, 1, 20, "code-x", "state-y"),
                     SocialService.ContinuationKey(1, 2, 30, "code-x", "state-y"),
                     SocialService.ContinuationKey(1, 2, 20, "code-xs", "tate-y"),
                 })
        {
            Assert.NotEqual(key, other);
        }
    }

    [Fact]
    public void StateBinding()
    {
        Assert.Equal("7:2:20:9", SocialService.StateBinding(TenantScope.Of(7), 2, 20, 9));
        Assert.Equal("0:2:20:9", SocialService.StateBinding(TenantScope.Ignore("测试"), 2, 20, 9));
    }

    /// <summary>昵称、头像按字符截到列宽。</summary>
    [Fact]
    public void Clip()
    {
        Assert.Equal("钉钉用户", SocialService.Clip("钉钉用户钉钉用户", 4));
        Assert.Equal("abc", SocialService.Clip("abc", 4));
        Assert.Equal(32, SocialService.Clip(new string('a', 40), 32).Length);
        Assert.Equal("😀😀", SocialService.Clip("😀😀😀", 2));
    }

    [Fact]
    public void AuthParamLength()
    {
        Assert.True(SocialAuthParams.WithinLength(null));
        Assert.True(SocialAuthParams.WithinLength(string.Concat(Enumerable.Repeat("码", 256))));
        Assert.False(SocialAuthParams.WithinLength(new string('a', 257)));
        Assert.Equal([SocialAuthParams.CodeTooLong], Messages(new SocialUserBindReqVO { Type = 20, Code = new string('a', 257), State = "s" }));
        Assert.Equal([SocialAuthParams.StateTooLong], Messages(new SocialUserBindReqVO { Type = 20, Code = "c", State = new string('a', 257) }));
        Assert.Equal([SocialAuthParams.CodeTooLong], Messages(new AuthSocialLoginReqVO { Type = 20, Code = new string('a', 257), State = "s" }));
        Assert.Equal([SocialAuthParams.StateTooLong],
            Messages(new AuthLoginReqVO { Username = "admin", Password = "admin123", SocialType = 20, SocialCode = "c", SocialState = new string('a', 257) }));
        Assert.Empty(Messages(new AuthLoginReqVO { Username = "admin", Password = "admin123" }));
    }

    /// <summary>@AssertTrue：企业微信要 agentId，支付宝小程序要 publicKey，空串同 null。</summary>
    [Fact]
    public void SocialClientSaveAssertTrue()
    {
        Assert.Equal(["agentId 不能为空"], Messages(new SocialClientSaveReqVO { SocialType = 30 }));
        Assert.Equal(["agentId 不能为空"], Messages(new SocialClientSaveReqVO { SocialType = 30, AgentId = "" }));
        Assert.Empty(Messages(new SocialClientSaveReqVO { SocialType = 30, AgentId = "1" }));
        Assert.Equal(["publicKey 不能为空"], Messages(new SocialClientSaveReqVO { SocialType = 40 }));
        Assert.Empty(Messages(new SocialClientSaveReqVO { SocialType = 20 }));
        Assert.Empty(Messages(new SocialClientSaveReqVO()));
    }

    private static List<string?> Messages(IValidatableObject value) =>
        value.Validate(new ValidationContext(value)).Select(result => result.ErrorMessage).ToList();

    /// <summary>详情与分页不返回令牌、授权码与 state，原始数据去掉凭据字段；绑定列表只有精简字段。</summary>
    [Fact]
    public void UserRespOf()
    {
        var row = new SocialUserDO
        {
            Id = 1,
            Type = 20,
            Openid = "u1",
            Token = "raw-token",
            RawTokenInfo = """{"accessToken":"at","expireIn":7200}""",
            Nickname = "n",
            RawUserInfo = """{"unionId":"u1"}""",
            Code = "c",
            State = "s",
            CreateTime = new DateTime(2026, 1, 2, 3, 4, 5, DateTimeKind.Unspecified),
        };
        var resp = SocialUserRespVO.Of(row);
        Assert.Null(resp.Token);
        Assert.Null(resp.Code);
        Assert.Null(resp.State);
        Assert.NotNull(resp.RawTokenInfo);
        Assert.DoesNotContain("\"at\"", resp.RawTokenInfo, StringComparison.Ordinal);
        Assert.Contains("7200", resp.RawTokenInfo, StringComparison.Ordinal);
        Assert.Equal("""{"unionId":"u1"}""", resp.RawUserInfo);
        Assert.Equal(row.CreateTime, resp.CreateTime);
        Assert.Null(SocialUserRespVO.Of(new SocialUserDO { RawTokenInfo = "{bad", RawUserInfo = null }).RawTokenInfo);
        var brief = SocialUserRespVO.BriefOf(row);
        Assert.Null(brief.RawTokenInfo);
        Assert.Null(brief.RawUserInfo);
        Assert.Null(brief.CreateTime);
        Assert.Equal("u1", brief.Openid);
        Assert.Equal("n", brief.Nickname);
    }

    /// <summary>测试开关只接受 http://127.0.0.1:端口（同 Go loadSocialAPIBaseOverride）。</summary>
    [Fact]
    public void SocialApiBaseOverride()
    {
        Assert.Null(ServerConfig.ParseSocialApiBaseOverride(null));
        Assert.Null(ServerConfig.ParseSocialApiBaseOverride(""));
        Assert.Equal("http://127.0.0.1:8080", ServerConfig.ParseSocialApiBaseOverride("http://127.0.0.1:8080"));
        Assert.Equal("http://127.0.0.1:8080", ServerConfig.ParseSocialApiBaseOverride("http://127.0.0.1:8080/"));
        Assert.Equal("http://127.0.0.1:80", ServerConfig.ParseSocialApiBaseOverride("http://127.0.0.1:080"));
        foreach (var bad in new[]
                 {
                     "https://127.0.0.1:8080", "http://localhost:8080", "http://127.0.0.2:8080", "http://u:p@127.0.0.1:8080",
                     "http://127.0.0.1:8080/x", "http://127.0.0.1:8080?a=1", "http://127.0.0.1:8080#f", "http://127.0.0.1",
                     "http://127.0.0.1:0", "http://127.0.0.1:65536", "http://127.0.0.1:-1", "http://127.0.0.1:8080//",
                 })
        {
            var e = Assert.Throws<InvalidOperationException>(() => ServerConfig.ParseSocialApiBaseOverride(bad));
            Assert.Contains("YUDAO_SOCIAL_API_BASE_OVERRIDE", e.Message, StringComparison.Ordinal);
        }
    }
}
