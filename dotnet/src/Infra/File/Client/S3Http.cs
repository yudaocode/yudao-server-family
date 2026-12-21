using System.Net;
using Amazon.Runtime;

namespace Yudao.Module.Infra.File.Client;

/// <summary>
/// 只按环境变量（<c>HTTP_PROXY</c>、<c>HTTPS_PROXY</c>、<c>NO_PROXY</c>，大小写均可）决定代理，不读操作系统的系统代理（macOS 的网络设置等）。
/// .NET 默认代理在 macOS 上会读系统代理，而 Go 的 <c>ProxyFromEnvironment</c>、Java 的 SDK 都不会；<c>bucket.localhost</c> 这类虚拟主机风格的
/// 本机地址不在系统代理的绕过列表里，会被送去代理而失败。匹配规则照 Go <c>httpproxy</c>：<c>*</c> 全部绕过；条目是主机名时匹配该主机及其子域
/// （前导 <c>.</c> 可省），可带端口；条目是 IP 或 CIDR 时按地址匹配；本机主机名（<c>localhost</c>）与回环地址总是绕过。
/// </summary>
internal sealed class EnvironmentProxy : IWebProxy
{
    private readonly Uri? _http;
    private readonly Uri? _https;
    private readonly string[] _noProxy;

    public EnvironmentProxy(string? httpProxy, string? httpsProxy, string? noProxy)
    {
        _http = ParseProxy(httpProxy);
        _https = ParseProxy(httpsProxy);
        _noProxy = (noProxy ?? "").Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(entry => entry.ToLowerInvariant()).ToArray();
        // 代理地址里的用户信息（http://user:pass@host:port）作为代理凭据
        if ((_https ?? _http) is { UserInfo.Length: > 0 } withUser)
        {
            var parts = withUser.UserInfo.Split(':', 2);
            Credentials = new NetworkCredential(Uri.UnescapeDataString(parts[0]), parts.Length > 1 ? Uri.UnescapeDataString(parts[1]) : "");
        }
    }

    /// <summary>读取进程的环境变量。</summary>
    public static EnvironmentProxy FromEnvironment() => new(
        Env("HTTP_PROXY", "http_proxy"), Env("HTTPS_PROXY", "https_proxy"), Env("NO_PROXY", "no_proxy"));

    public ICredentials? Credentials { get; set; }

    private static string? Env(string upper, string lower)
    {
        var value = Environment.GetEnvironmentVariable(upper);
        return string.IsNullOrWhiteSpace(value) ? Environment.GetEnvironmentVariable(lower) : value;
    }

    private static Uri? ParseProxy(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return null;
        }
        var trimmed = text.Trim();
        if (!trimmed.Contains("://", StringComparison.Ordinal))
        {
            trimmed = "http://" + trimmed;
        }
        return Uri.TryCreate(trimmed, UriKind.Absolute, out var uri) && uri.Host.Length > 0 ? uri : null;
    }

    public Uri? GetProxy(Uri destination)
    {
        if (IsBypassed(destination))
        {
            return null;
        }
        return destination.Scheme == Uri.UriSchemeHttps ? _https : _http;
    }

    public bool IsBypassed(Uri host)
    {
        var proxy = host.Scheme == Uri.UriSchemeHttps ? _https : _http;
        if (proxy is null)
        {
            return true;
        }
        var name = host.IdnHost.ToLowerInvariant();
        if (name == "localhost" || (IPAddress.TryParse(name.Trim('[', ']'), out var loopback) && IPAddress.IsLoopback(loopback)))
        {
            return true;
        }
        foreach (var entry in _noProxy)
        {
            if (entry == "*" || Matches(entry, name, host.Port))
            {
                return true;
            }
        }
        return false;
    }

    private static bool Matches(string entry, string host, int port)
    {
        if (entry.Contains('/', StringComparison.Ordinal))
        {
            return IPNetwork.TryParse(entry, out var network) && IPAddress.TryParse(host.Trim('[', ']'), out var address) && network.Contains(address);
        }
        var pattern = entry;
        var colon = pattern.LastIndexOf(':');
        if (colon > 0 && !pattern.EndsWith(']') && pattern.IndexOf(':', StringComparison.Ordinal) == colon)
        {
            if (!int.TryParse(pattern[(colon + 1)..], out var entryPort) || entryPort != port)
            {
                return false;
            }
            pattern = pattern[..colon];
        }
        if (IPAddress.TryParse(pattern.Trim('[', ']'), out var entryAddress))
        {
            return IPAddress.TryParse(host.Trim('[', ']'), out var hostAddress) && entryAddress.Equals(hostAddress);
        }
        pattern = pattern.TrimStart('.');
        return pattern.Length > 0 && (host == pattern || host.EndsWith("." + pattern, StringComparison.Ordinal));
    }
}

/// <summary>
/// AWSSDK 的 HTTP 客户端：<see cref="SocketsHttpHandler"/> 加 <see cref="EnvironmentProxy"/>。重定向由 SDK 自己处理（S3 的 307），不自动跟随；
/// 不使用 cookie，不自动解压（对象内容原样读写）。超时由 SDK 的 <c>ClientConfig</c> 控制，这里不设 <c>HttpClient.Timeout</c>。
/// </summary>
internal sealed class EnvironmentProxyHttpClientFactory : HttpClientFactory
{
    public static EnvironmentProxyHttpClientFactory Instance { get; } = new();

    public override HttpClient CreateHttpClient(IClientConfig clientConfig)
    {
        var handler = new SocketsHttpHandler
        {
            Proxy = EnvironmentProxy.FromEnvironment(),
            UseProxy = true,
            AllowAutoRedirect = false,
            UseCookies = false,
            AutomaticDecompression = DecompressionMethods.None,
        };
        if (clientConfig.ConnectTimeout is { } connectTimeout)
        {
            handler.ConnectTimeout = connectTimeout;
        }
        return new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
    }

    public override string GetConfigUniqueString(IClientConfig clientConfig) =>
        "yudao-env-proxy|" + clientConfig.ConnectTimeout?.TotalMilliseconds.ToString(System.Globalization.CultureInfo.InvariantCulture);
}
