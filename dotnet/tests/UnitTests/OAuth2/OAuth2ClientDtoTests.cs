using Xunit;
using Yudao.Module.System.Dal;
using Yudao.Module.System.OAuth2;

namespace Yudao.UnitTests.OAuth2;

/// <summary>OAuth2 客户端的请求校验与列表列读写（规则同 Go <c>oauth2/client</c>、<c>hutool.IsTypeJSON</c>）。</summary>
public class OAuth2ClientDtoTests
{
    /// <summary>hutool JSONUtil.isTypeJSON：去掉首尾空白（含 hutool 认定的 U+FEFF 等）后以 {} 或 [] 包裹，只看首尾字符。</summary>
    [Fact]
    public void IsTypeJson()
    {
        foreach (var text in new[] { "{}", "[]", " [x] ", "{not json}", "\uFEFF{}\u3000", "\t{\"a\":1}\n" })
        {
            Assert.True(OAuth2ClientSaveReqVO.IsTypeJson(text), text);
        }
        foreach (var text in new[] { "", " ", "{", "abc", " {x ", "[}", " " })
        {
            Assert.False(OAuth2ClientSaveReqVO.IsTypeJson(text), text);
        }
    }

    [Fact]
    public void StringListColumns()
    {
        Assert.Equal("[\"a\",null,\"b\"]", JacksonStringList.Encode(["a", null, "b"]));
        Assert.Equal("[]", JacksonStringList.Encode([]));
        Assert.Null(JacksonStringList.EncodeNullable(null));
        Assert.Equal(["1", "true", null, "x"], JacksonStringList.Decode("[1,true,null,\"x\"]", "c"));
        Assert.Null(JacksonStringList.Decode(" ", "c"));
        Assert.Null(JacksonStringList.Decode("null", "c"));
        Assert.Throws<InvalidOperationException>(() => JacksonStringList.Decode("{}", "c"));
        Assert.Throws<InvalidOperationException>(() => JacksonStringList.Decode("[[1]]", "c"));
    }
}
