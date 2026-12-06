using StackExchange.Redis;

namespace Yudao.Framework.Redis;

/// <summary>
/// Redis 连接：解析 <c>redis://[:密码@]主机:端口[/库号]</c>。解析失败时只报固定的格式说明，不回显原地址。
/// </summary>
public static class RedisConnections
{
    public static ConfigurationOptions Parse(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || (uri.Scheme != "redis" && uri.Scheme != "rediss")
            || string.IsNullOrEmpty(uri.Host))
        {
            throw new FormatException("YUDAO_REDIS_URL 格式应为 redis://[:密码@]主机:端口[/库号]");
        }
        var options = new ConfigurationOptions
        {
            AbortOnConnectFail = true,
            Ssl = uri.Scheme == "rediss",
            ConnectTimeout = 5000,
            SyncTimeout = 5000,
            AsyncTimeout = 5000,
        };
        options.EndPoints.Add(uri.Host, uri.IsDefaultPort || uri.Port < 0 ? 6379 : uri.Port);
        if (uri.UserInfo.Length > 0)
        {
            var parts = uri.UserInfo.Split(':', 2);
            if (parts.Length == 2)
            {
                if (parts[0].Length > 0)
                {
                    options.User = Uri.UnescapeDataString(parts[0]);
                }
                options.Password = Uri.UnescapeDataString(parts[1]);
            }
            else
            {
                options.Password = Uri.UnescapeDataString(parts[0]);
            }
        }
        var database = uri.AbsolutePath.Trim('/');
        if (database.Length > 0)
        {
            options.DefaultDatabase = int.TryParse(database, out var index) && index >= 0
                ? index
                : throw new FormatException("YUDAO_REDIS_URL 的库号应为非负整数");
        }
        return options;
    }

    public static async Task<IConnectionMultiplexer> ConnectAsync(string url) =>
        await ConnectionMultiplexer.ConnectAsync(Parse(url)).ConfigureAwait(false);
}
