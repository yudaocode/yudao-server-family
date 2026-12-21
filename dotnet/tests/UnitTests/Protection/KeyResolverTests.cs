using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Protection;

namespace Yudao.UnitTests.Protection;

/// <summary>
/// 五种 Key 解析器：Default、User、ClientIp、ServerNode 取 MD5(方法 + 参数 + 各自的部分)，Expression 直接用求值结果（不取 MD5），
/// 同 Java 的 <c>DefaultRateLimiterKeyResolver</c> 等。
/// </summary>
public class KeyResolverTests
{
    private static KeyContext Context(long? userId = 7, int? userType = 2, string? ip = "1.2.3.4") => new()
    {
        Method = "M",
        Args = ["a", 1],
        ParameterNames = ["name", "count"],
        LoginUserId = userId,
        LoginUserType = userType,
        ClientIp = ip,
    };

    [Fact]
    public void DefaultIsGlobal()
    {
        Assert.Equal(ProtectionKeys.Md5("Ma,1"), new DefaultKeyResolver().Resolve(Context(), ""));
        Assert.Equal(new DefaultKeyResolver().Resolve(Context(), ""), new DefaultKeyResolver().Resolve(Context(null, null, null), "ignored"));
    }

    [Fact]
    public void UserAppendsIdAndTypeAndNullWhenAnonymous()
    {
        Assert.Equal(ProtectionKeys.Md5("Ma,172"), new UserKeyResolver().Resolve(Context(), ""));
        Assert.Equal(ProtectionKeys.Md5("Ma,1nullnull"), new UserKeyResolver().Resolve(Context(null, null), ""));
        Assert.NotEqual(new UserKeyResolver().Resolve(Context(7), ""), new UserKeyResolver().Resolve(Context(8), ""));
    }

    [Fact]
    public void ClientIpAppendsIpAndNullWithoutRequest()
    {
        Assert.Equal(ProtectionKeys.Md5("Ma,11.2.3.4"), new ClientIpKeyResolver().Resolve(Context(), ""));
        Assert.Equal(ProtectionKeys.Md5("Ma,1null"), new ClientIpKeyResolver().Resolve(Context(ip: null), ""));
    }

    [Fact]
    public void ServerNodeAppendsGivenNodeOrCurrentHostAndPid()
    {
        Assert.Equal(ProtectionKeys.Md5("Ma,1n1"), new ServerNodeKeyResolver("n1").Resolve(Context(), ""));
        Assert.Equal(ProtectionKeys.Md5("Ma,1" + ProtectionKeys.CurrentNode), new ServerNodeKeyResolver().Resolve(Context(), ""));
        Assert.Equal(ProtectionKeys.Md5("Ma,1" + ProtectionKeys.CurrentNode), new ServerNodeKeyResolver("").Resolve(Context(), ""));
    }

    [Fact]
    public void ExpressionUsesEvaluatorResultAsIs()
    {
        var evaluator = new DelegateKeyExpressionEvaluator((key, keyArg) => keyArg + ":" + key.ParameterNames[0] + "=" + key.Args[0]);
        Assert.Equal("#name:name=a", new ExpressionKeyResolver(evaluator).Resolve(Context(), "#name"));
    }

    [Fact]
    public void ExpressionWithoutEvaluatorIsASystemError()
    {
        var error = Assert.Throws<InvalidOperationException>(() => { _ = new ExpressionKeyResolver().Resolve(Context(), "#name"); });
        Assert.Contains("IKeyExpressionEvaluator", error.Message, StringComparison.Ordinal);
    }

    private sealed class CustomResolver(string prefix) : IKeyResolver
    {
        public string Resolve(KeyContext key, string keyArg) => prefix + key.Method;
    }

    [Fact]
    public void ResolverTypeComesFromDiThenFromActivator()
    {
        var registered = new ServiceCollection().AddSingleton(new CustomResolver("registered:")).BuildServiceProvider();
        Assert.Equal("registered:M", ProtectionFilterSupport.ResolveKeyResolver(registered, typeof(CustomResolver)).Resolve(Context(), ""));

        var plain = new ServiceCollection().AddSingleton("created:").BuildServiceProvider();
        Assert.Equal("created:M", ProtectionFilterSupport.ResolveKeyResolver(plain, typeof(CustomResolver)).Resolve(Context(), ""));
    }

    [Fact]
    public void ResolverTypeMustImplementInterface()
    {
        var services = new ServiceCollection().BuildServiceProvider();
        var error = Assert.Throws<InvalidOperationException>(() => { _ = ProtectionFilterSupport.ResolveKeyResolver(services, typeof(string)); });
        Assert.Contains("IKeyResolver", error.Message, StringComparison.Ordinal);
    }
}
