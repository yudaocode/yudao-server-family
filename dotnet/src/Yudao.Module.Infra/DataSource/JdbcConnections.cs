using System.Data.Common;
using System.Globalization;
using System.Text;
using MySqlConnector;
using Npgsql;

namespace Yudao.Module.Infra.DataSource;

/// <summary>JDBC 地址里的一个主机。</summary>
internal readonly record struct JdbcHost(string Host, int Port);

/// <summary>
/// 解析后的 JDBC 地址：只支持 <c>jdbc:mysql://</c> 与 <c>jdbc:postgresql://</c>（带了 MySqlConnector 与 Npgsql 两种驱动）。
/// </summary>
internal sealed record JdbcUrl(string Kind, IReadOnlyList<JdbcHost> Hosts, string Database, IReadOnlyDictionary<string, List<string>> Params)
{
    public const string MySql = "mysql";

    public const string PostgreSql = "postgresql";

    /// <summary>参数的第一个值，没有时为空串（Go <c>url.Values#Get</c>）。</summary>
    public string Param(string name) => Params.TryGetValue(name, out var values) && values.Count > 0 ? values[0] : "";
}

/// <summary>
/// Java <c>JdbcUtils#isConnectionOK</c> 的连接校验（与 Go <c>infra/db/jdbc.go</c> 同一套规则）：按 Connector/J 与 pgjdbc 的常见写法
/// 解析地址，能建立连接即为成功，任何错误都按失败。
/// </summary>
internal static class JdbcConnections
{
    /// <summary>连接校验的超时（Java 走 JDBC 驱动的默认值：Connector/J 不限时，pgjdbc 10 秒）。</summary>
    internal static readonly TimeSpan ConnectTimeout = TimeSpan.FromSeconds(5);

    /// <summary>
    /// <c>jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]</c>。主机为空时是 localhost，端口默认 3306、5432；IPv6 主机写在方括号里。
    /// 前缀区分大小写、不去空白（DriverManager 找不到接受该地址的驱动时同样失败）。其它写法（Connector/J 的 <c>address=(…)</c>、
    /// 带 <c>用户@</c> 的主机）不支持，按无法连接处理，返回 null。
    /// </summary>
    internal static JdbcUrl? Parse(string raw)
    {
        string kind;
        string rest;
        if (raw.StartsWith("jdbc:mysql://", StringComparison.Ordinal))
        {
            (kind, rest) = (JdbcUrl.MySql, raw["jdbc:mysql://".Length..]);
        }
        else if (raw.StartsWith("jdbc:postgresql://", StringComparison.Ordinal))
        {
            (kind, rest) = (JdbcUrl.PostgreSql, raw["jdbc:postgresql://".Length..]);
        }
        else
        {
            return null;
        }
        var defaultPort = kind == JdbcUrl.MySql ? 3306 : 5432;
        var query = "";
        if (rest.IndexOf('?', StringComparison.Ordinal) is var q and >= 0)
        {
            (rest, query) = (rest[..q], rest[(q + 1)..]);
        }
        var parameters = ParseQuery(query);
        if (parameters is null)
        {
            return null;
        }
        var authority = rest;
        var database = "";
        if (rest.IndexOf('/', StringComparison.Ordinal) is var slash and >= 0)
        {
            (authority, database) = (rest[..slash], rest[(slash + 1)..]);
        }
        if (Unescape(database, plusAsSpace: false) is not { } decodedDatabase || authority.AsSpan().ContainsAny("@()"))
        {
            return null;
        }
        var hosts = new List<JdbcHost>();
        foreach (var item in authority.Split(','))
        {
            if (SplitHostPort(item, defaultPort) is not { } host)
            {
                return null;
            }
            hosts.Add(host);
        }
        return new JdbcUrl(kind, hosts, decodedDatabase, parameters);
    }

    private static JdbcHost? SplitHostPort(string item, int defaultPort)
    {
        var host = item;
        var portText = "";
        if (item.StartsWith('['))
        {
            var end = item.IndexOf(']', StringComparison.Ordinal);
            if (end < 0)
            {
                return null;
            }
            (host, portText) = (item[1..end], item[(end + 1)..]);
            if (portText.Length > 0)
            {
                if (!portText.StartsWith(':'))
                {
                    return null;
                }
                portText = portText[1..];
            }
        }
        else if (item.LastIndexOf(':') is var colon and >= 0)
        {
            (host, portText) = (item[..colon], item[(colon + 1)..]);
        }
        if (host.Length == 0)
        {
            host = "localhost";
        }
        var port = defaultPort;
        if (portText.Length > 0)
        {
            if (!int.TryParse(portText, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out port) || port is <= 0 or > 65535)
            {
                return null;
            }
        }
        return new JdbcHost(host, port);
    }

    /// <summary>查询串：<c>&amp;</c> 分隔，键值按 <c>=</c> 拆开，<c>+</c> 为空格，百分号转义不合法时整体不支持（Go <c>url.ParseQuery</c>）。</summary>
    private static Dictionary<string, List<string>>? ParseQuery(string query)
    {
        var result = new Dictionary<string, List<string>>(StringComparer.Ordinal);
        foreach (var pair in query.Split('&'))
        {
            if (pair.Length == 0)
            {
                continue;
            }
            if (pair.Contains(';', StringComparison.Ordinal))
            {
                return null;
            }
            var eq = pair.IndexOf('=', StringComparison.Ordinal);
            var key = Unescape(eq < 0 ? pair : pair[..eq], plusAsSpace: true);
            var value = Unescape(eq < 0 ? "" : pair[(eq + 1)..], plusAsSpace: true);
            if (key is null || value is null)
            {
                return null;
            }
            if (!result.TryGetValue(key, out var values))
            {
                result[key] = values = [];
            }
            values.Add(value);
        }
        return result;
    }

    /// <summary>百分号解码（UTF-8）；<c>%</c> 后不是两位十六进制时为 null。</summary>
    private static string? Unescape(string text, bool plusAsSpace)
    {
        if (!text.Contains('%', StringComparison.Ordinal) && !(plusAsSpace && text.Contains('+', StringComparison.Ordinal)))
        {
            return text;
        }
        var bytes = new List<byte>(text.Length);
        for (var i = 0; i < text.Length; i++)
        {
            var c = text[i];
            if (c == '%')
            {
                if (i + 2 >= text.Length || !char.IsAsciiHexDigit(text[i + 1]) || !char.IsAsciiHexDigit(text[i + 2]))
                {
                    return null;
                }
                bytes.Add(byte.Parse(text.AsSpan(i + 1, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                i += 2;
            }
            else if (c == '+' && plusAsSpace)
            {
                bytes.Add((byte)' ');
            }
            else
            {
                bytes.AddRange(Encoding.UTF8.GetBytes(c.ToString()));
            }
        }
        return Encoding.UTF8.GetString([.. bytes]);
    }

    /// <summary>能连上为 true；地址不支持、连不上、认证失败、库不存在等任何错误都为 false。多个主机依次尝试，总共不超过 <see cref="ConnectTimeout"/>。</summary>
    internal static async Task<bool> IsConnectionOkAsync(string rawUrl, string username, string password)
    {
        if (Parse(rawUrl) is not { } parsed)
        {
            return false;
        }
        using var timeout = new CancellationTokenSource(ConnectTimeout);
        foreach (var host in parsed.Hosts)
        {
            try
            {
                await using var connection = Create(parsed, host, username, password);
                await connection.OpenAsync(timeout.Token).ConfigureAwait(false);
                return true;
            }
#pragma warning disable CA1031 // 与 JdbcUtils#isConnectionOK 一样，任何错误都只算连不上
            catch (Exception)
#pragma warning restore CA1031
            {
                if (timeout.IsCancellationRequested)
                {
                    return false;
                }
            }
        }
        return false;
    }

    /// <summary>
    /// 打开数据源的连接供代码生成读取表结构（Java DatabaseTableServiceImpl 每次新建 JDBC 连接）。地址规则、多主机依次尝试与
    /// 5 秒总超时同 <see cref="IsConnectionOkAsync"/>；地址不支持或都连不上时抛出（按系统异常），调用方负责释放连接。
    /// </summary>
    internal static async Task<(DbConnection Connection, string Kind)> OpenAsync(string rawUrl, string username, string password)
    {
        var parsed = Parse(rawUrl) ?? throw new InvalidOperationException("不支持的 JDBC 地址（只支持 jdbc:mysql://、jdbc:postgresql://）");
        using var timeout = new CancellationTokenSource(ConnectTimeout);
        Exception? last = null;
        foreach (var host in parsed.Hosts)
        {
            var connection = Create(parsed, host, username, password);
            try
            {
                await connection.OpenAsync(timeout.Token).ConfigureAwait(false);
                return (connection, parsed.Kind);
            }
#pragma warning disable CA1031 // 依次尝试下一个主机，全部失败后抛出最后一个错误
            catch (Exception e)
#pragma warning restore CA1031
            {
                await connection.DisposeAsync().ConfigureAwait(false);
                last = e;
                if (timeout.IsCancellationRequested)
                {
                    break;
                }
            }
        }
        throw new InvalidOperationException("连接数据源失败", last);
    }

    private static DbConnection Create(JdbcUrl parsed, JdbcHost host, string username, string password) =>
        parsed.Kind == JdbcUrl.MySql
            ? new MySqlConnection(MySqlConnectionString(parsed, host, username, password))
            : new NpgsqlConnection(PostgreSqlConnectionString(parsed, host, username, password));

    /// <summary>
    /// Connector/J 的 sslMode（默认 PREFERRED；旧参数 useSSL=false 即 DISABLED、useSSL=true 即 REQUIRED）换成 MySqlConnector 的 SslMode。
    /// </summary>
    internal static MySqlSslMode MySqlSsl(JdbcUrl parsed)
    {
        var mode = parsed.Param("sslMode").ToUpperInvariant();
        if (mode.Length == 0)
        {
            mode = parsed.Param("useSSL").ToLowerInvariant() switch
            {
                "false" => "DISABLED",
                "true" => "REQUIRED",
                _ => "PREFERRED",
            };
        }
        return mode switch
        {
            "DISABLED" => MySqlSslMode.None,
            "REQUIRED" => MySqlSslMode.Required,
            "VERIFY_CA" => MySqlSslMode.VerifyCA,
            "VERIFY_IDENTITY" => MySqlSslMode.VerifyFull,
            _ => MySqlSslMode.Preferred,
        };
    }

    /// <summary>
    /// 其余 Connector/J 参数（serverTimezone 等）不影响能否连上，不转换。与 Go 的 go-sql-driver 一样，明文连接上允许向服务端取 RSA
    /// 公钥完成 caching_sha2_password 认证（不看 allowPublicKeyRetrieval）。
    /// </summary>
    internal static string MySqlConnectionString(JdbcUrl parsed, JdbcHost host, string username, string password) =>
        new MySqlConnectionStringBuilder
        {
            Server = host.Host,
            Port = (uint)host.Port,
            Database = parsed.Database,
            UserID = username,
            Password = password,
            SslMode = MySqlSsl(parsed),
            AllowPublicKeyRetrieval = true,
            ConnectionTimeout = (uint)ConnectTimeout.TotalSeconds,
            Pooling = false,
        }.ConnectionString;

    /// <summary>
    /// pgjdbc 的 sslmode（默认 prefer；只写 ssl=true 时为 verify-full）交给 Npgsql，取值不认识时连接失败；currentSchema 作为
    /// search_path、ApplicationName 作为 application_name，其余参数不转换。库名为空时与 pgjdbc 一样用用户名。
    /// </summary>
    internal static string PostgreSqlConnectionString(JdbcUrl parsed, JdbcHost host, string username, string password)
    {
        var sslmode = parsed.Param("sslmode");
        if (sslmode.Length == 0)
        {
            sslmode = string.Equals(parsed.Param("ssl"), "true", StringComparison.OrdinalIgnoreCase) ? "verify-full" : "prefer";
        }
        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = host.Host,
            Port = host.Port,
            Username = username,
            Password = password,
            Database = parsed.Database.Length > 0 ? parsed.Database : username,
            Timeout = (int)ConnectTimeout.TotalSeconds,
            Pooling = false,
        };
        builder["SSL Mode"] = sslmode.Replace("-", "", StringComparison.Ordinal);
        if (parsed.Param("currentSchema") is { Length: > 0 } schema)
        {
            builder.SearchPath = schema;
        }
        if (parsed.Param("ApplicationName") is { Length: > 0 } name)
        {
            builder.ApplicationName = name;
        }
        return builder.ConnectionString;
    }
}
