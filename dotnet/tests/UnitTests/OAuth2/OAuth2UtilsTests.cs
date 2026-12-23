using System.Text;
using Xunit;
using Yudao.Module.System.OAuth2;

namespace Yudao.UnitTests.OAuth2;

public class OAuth2UtilsTests
{
    [Theory]
    [InlineData("https://a.cn/cb", "x y&z=1+2", "https://a.cn/cb?code=c&state=x%20y%26z%3D1+2")]
    [InlineData("https://a.cn/cb?k=v&k=w&flag", "s", "https://a.cn/cb?k=v&k=w&flag&code=c&state=s")]
    [InlineData("https://a.cn:8080/cb#/home?x=1", "s", "https://a.cn:8080/cb?code=c&state=s#/home?x=1")]
    [InlineData("https://a.cn/中 文?名=值", "中", "https://a.cn/中%20文?名=值&code=c&state=%E4%B8%AD")]
    [InlineData("https://a.cn/%E4%B8%AD?q=%20", "", "https://a.cn/%E4%B8%AD?q=%20&code=c&state=")]
    [InlineData("app://login", "s", "app://login?code=c&state=s")]
    [InlineData("http://u:p@[::1]:80/", null, "http://u:p@[::1]:80/?code=c")]
    public void CodeIsAppendedToTheQuery(string redirectUri, string? state, string expected) =>
        Assert.Equal(expected, OAuth2Utils.BuildAuthorizationCodeRedirectUri(redirectUri, "c", state));

    [Fact]
    public void ImplicitTokenIsWrittenToTheFragment()
    {
        var info = OAuth2Utils.ParseJsonMap("""{"tenant":"芋 道","n":1.0,"none":null,"list":[1,"a"]}""");
        Assert.Equal("https://a.cn/cb?k=v#old&access_token=t&token_type=bearer&state=%7Bx%7D&expires_in=7&scope=user.read%20user.write"
            + "&tenant=%E8%8A%8B%20%E9%81%93&n=1.0&list=%5B1,%20a%5D",
            OAuth2Utils.BuildImplicitRedirectUri("https://a.cn/cb?k=v#old", "t", "{x}", 7, ["user.read", "user.write"], info));
        Assert.Equal("https://a.cn/cb#access_token=t&token_type=bearer&expires_in=0",
            OAuth2Utils.BuildImplicitRedirectUri("https://a.cn/cb", "t", null, 0, [], null));
    }

    [Theory]
    [InlineData("code", "https://a.cn/cb?error=access_denied&error_description=User%20denied%20access&state=s")]
    [InlineData("token", "https://a.cn/cb#error=access_denied&error_description=User%20denied%20access&state=s")]
    public void DenialFollowsTheResponseType(string responseType, string expected) =>
        Assert.Equal(expected, OAuth2Utils.BuildUnsuccessfulRedirect("https://a.cn/cb", responseType, "s", "access_denied", "User denied access"));

    [Theory]
    [InlineData("mailto:a@b.cn")]
    [InlineData("https:///cb")]
    public void UnsupportedRedirectUriFails(string redirectUri) =>
        Assert.Throws<InvalidOperationException>(() => OAuth2Utils.BuildAuthorizationCodeRedirectUri(redirectUri, "c", null));

    [Theory]
    [InlineData("id:secret", "id", "secret")]
    [InlineData("id:a:b", "id", "a:b")]
    [InlineData("id", "id", "")]
    [InlineData(":s", "", "s")]
    [InlineData("客户端:密钥", "客户端", "密钥")]
    public void BasicHeaderIsSplitAtTheFirstColon(string text, string clientId, string clientSecret)
    {
        var encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
        Assert.Equal((clientId, clientSecret), OAuth2Utils.ParseBasicHeader("Basic " + encoded));
        Assert.Equal((clientId, clientSecret), OAuth2Utils.ParseBasicHeader("Basic " + encoded.TrimEnd('=').Replace('+', '-').Replace('/', '_') + " "));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("Bearer abc")]
    [InlineData("Basic  ")]
    public void OtherHeadersAreNotBasic(string? header) => Assert.Null(OAuth2Utils.ParseBasicHeader(header));

    [Fact]
    public void ScopesKeepEmptyItems()
    {
        Assert.Empty(OAuth2Utils.BuildScopes(null));
        Assert.Equal([""], OAuth2Utils.BuildScopes(""));
        Assert.Equal(["a", "", "b"], OAuth2Utils.BuildScopes("a  b"));
        Assert.Null(OAuth2Utils.BuildScopeStr(null));
        Assert.Equal("a null", OAuth2Utils.BuildScopeStr(["a", null]));
        Assert.True(OAuth2Utils.ContainsAll(null, []));
        Assert.False(OAuth2Utils.ContainsAll(null, ["a"]));
        Assert.False(OAuth2Utils.ContainsAll(["a"], ["a", "b"]));
        Assert.True(OAuth2Utils.ContainsAll(["a", "b"], ["b"]));
        Assert.Null(OAuth2Utils.ParseJsonMap("null"));
        Assert.Throws<InvalidOperationException>(() => OAuth2Utils.ParseJsonMap("[]"));
        Assert.Equal(-1, OAuth2Utils.GetExpiresIn(new DateTime(2026, 1, 1), new DateTime(2026, 1, 1).AddSeconds(1.9)));
    }
}
