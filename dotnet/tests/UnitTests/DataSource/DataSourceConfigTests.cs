using System.Diagnostics;
using System.Security.Cryptography;
using Microsoft.Data.SqlClient;
using MySqlConnector;
using Npgsql;
using Xunit;
using Yudao.Framework.Db;
using Yudao.Module.Infra.DataSource;

namespace Yudao.UnitTests.DataSource;

/// <summary>
/// 数据源配置的纯逻辑（移植 Go <c>framework/db/encrypt_test.go</c> 与 <c>infra/db/jdbc_test.go</c> 的用例）：字段加密、JDBC 地址解析、
/// 主库展示与连不上时的失败。
/// </summary>
public class DataSourceConfigTests
{
    /// <summary>期望值来自 hutool 5.8.48（JDK 17.0.17）以默认密钥实跑（Go 同一组用例）。</summary>
    [Fact]
    public void EncryptorMatchesHutool()
    {
        var encryptor = new FieldEncryptor(FieldEncryptor.DefaultPassword);
        (string Plain, string Cipher)[] encrypted =
        [
            ("", "AOY0PxDQpIocg5/NKCUmKA=="),
            ("secret", "6SAQOExK582dHFVSfjvmMg=="),
            ("密码 p@ss", "vJR7JSXbnYzu31rJDjYZpA=="),
            ("0123456789abcdef", "hBn+JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig="),
            (new string('x', 40), "SM7Oc/Aogw1gYhUCYNoDPkjOznPwKIMNYGIVAmDaAz4MzuubJVil4CoHaFqsR1Q4"),
        ];
        foreach (var (plain, cipher) in encrypted)
        {
            Assert.Equal(cipher, encryptor.EncryptBase64(plain));
            Assert.Equal(plain, encryptor.DecryptStr(cipher));
        }
        (string Input, string Plain)[] decrypted =
        [
            ("", ""),
            ("6SAQOExK582dHFVSfjvmMg==", "secret"),
            ("6SAQOExK582dHFVSfjvmMg", "secret"),
            (" 6SAQOExK582dHFVSfjvmMg==\n", "secret"),
            ("e92010384c4ae7cd9d1c55527e3be632", "secret"),
            ("E92010384C4AE7CD9D1C55527E3BE632", "secret"),
            // URL 安全字母表同样可解（hutool 解码表兼容两种字母表）
            ("hBn-JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=", "0123456789abcdef"),
        ];
        foreach (var (input, plain) in decrypted)
        {
            Assert.Equal(plain, encryptor.DecryptStr(input));
        }
        string[] invalid =
        [
            "6SAQOExK582dHFVSfjvmMg=={", "zz6SAQOExK582dHFVSfjvmMg==", "92010384c4ae7cd9d1c55527e3be632", "abc", "AAAA",
            "6SAQOExK582dHFVSfjvm",
        ];
        foreach (var input in invalid)
        {
            Assert.ThrowsAny<CryptographicException>(() => encryptor.DecryptStr(input));
        }
        Assert.Throws<ArgumentException>(() => new FieldEncryptor("short"));
        Assert.Throws<ArgumentException>(() => new FieldEncryptor(""));
    }

    [Fact]
    public void ParseJdbcUrl()
    {
        (string Raw, string Kind, JdbcHost[] Hosts, string Database)[] cases =
        [
            ("jdbc:mysql://127.0.0.1:3306/ruoyi-vue-pro?useSSL=false&serverTimezone=Asia/Shanghai", JdbcUrl.MySql,
                [new("127.0.0.1", 3306)], "ruoyi-vue-pro"),
            ("jdbc:mysql://db.example/yudao", JdbcUrl.MySql, [new("db.example", 3306)], "yudao"),
            ("jdbc:mysql://", JdbcUrl.MySql, [new("localhost", 3306)], ""),
            ("jdbc:mysql://h1:3307,h2/x", JdbcUrl.MySql, [new("h1", 3307), new("h2", 3306)], "x"),
            ("jdbc:mysql://[::1]:3310/x%20y", JdbcUrl.MySql, [new("::1", 3310)], "x y"),
            ("jdbc:postgresql://127.0.0.1/yudao?sslmode=disable&currentSchema=s1", JdbcUrl.PostgreSql,
                [new("127.0.0.1", 5432)], "yudao"),
            ("jdbc:postgresql://[::1]/", JdbcUrl.PostgreSql, [new("::1", 5432)], ""),
            ("jdbc:opengauss://h1,h2:15400/yudao?currentSchema=s1", JdbcUrl.PostgreSql, [new("h1", 5432), new("h2", 15400)], "yudao"),
            ("jdbc:kingbase8://h/yudao", JdbcUrl.PostgreSql, [new("h", 54321)], "yudao"),
            // Java application-local.yaml 的 SQL Server 示例
            ("jdbc:sqlserver://127.0.0.1:1433;DatabaseName=ruoyi-vue-pro;SelectMethod=cursor;encrypt=false;useUnicode=true", JdbcUrl.SqlServer,
                [new("127.0.0.1", 1433)], "ruoyi-vue-pro"),
            ("jdbc:sqlserver://h;database={a;b}}c};", JdbcUrl.SqlServer, [new("h", 1433)], "a;b}c"),
            ("jdbc:sqlserver://", JdbcUrl.SqlServer, [new("localhost", 1433)], ""),
        ];
        foreach (var (raw, kind, hosts, database) in cases)
        {
            var parsed = JdbcConnections.Parse(raw);
            Assert.NotNull(parsed);
            Assert.Equal((kind, database), (parsed.Kind, parsed.Database));
            Assert.Equal(hosts, parsed.Hosts);
        }
        Assert.Equal("s1", JdbcConnections.Parse("jdbc:postgresql://h/x?currentSchema=s1")!.Param("currentSchema"));
        string[] unsupported =
        [
            "", " jdbc:mysql://h/x", "JDBC:MYSQL://h/x", "mysql://h/x", "jdbc:mysql:h/x", "jdbc:dm://h/x", "jdbc:oracle:thin:@127.0.0.1:1521:xe",
            "jdbc:sqlserver://h\\sqlexpress;databaseName=x", "jdbc:sqlserver://h;databaseName", "jdbc:sqlserver://h;databaseName={x",
            "jdbc:mysql://user:pw@h/x", "jdbc:mysql://address=(host=h)(port=3306)/x", "jdbc:mysql://h:0/x", "jdbc:mysql://h:70000/x",
            "jdbc:mysql://h:abc/x", "jdbc:mysql://[::1/x", "jdbc:mysql://h/x?a=%zz", "jdbc:mysql://h/x%2",
        ];
        foreach (var raw in unsupported)
        {
            Assert.Null(JdbcConnections.Parse(raw));
        }
    }

    [Fact]
    public void MySqlSsl()
    {
        (string Query, MySqlSslMode Want)[] cases =
        [
            ("", MySqlSslMode.Preferred), ("useSSL=false", MySqlSslMode.None), ("useSSL=true", MySqlSslMode.Required),
            ("sslMode=DISABLED&useSSL=true", MySqlSslMode.None), ("sslMode=required", MySqlSslMode.Required),
            ("sslMode=VERIFY_CA", MySqlSslMode.VerifyCA), ("sslMode=VERIFY_IDENTITY", MySqlSslMode.VerifyFull),
            ("sslMode=PREFERRED&useSSL=false", MySqlSslMode.Preferred),
        ];
        foreach (var (query, want) in cases)
        {
            Assert.Equal(want, JdbcConnections.MySqlSsl(JdbcConnections.Parse("jdbc:mysql://h/x?" + query)!));
        }
    }

    [Fact]
    public void PostgreSqlConnectionString()
    {
        var parsed = JdbcConnections.Parse("jdbc:postgresql://h:5433/?ssl=true&currentSchema=s1&ApplicationName=app")!;
        var builder = new NpgsqlConnectionStringBuilder(
            JdbcConnections.PostgreSqlConnectionString(parsed, parsed.Hosts[0], "u's", "p\\w"));
        Assert.Equal(("h", 5433, "u's", "p\\w", "u's"), (builder.Host, builder.Port, builder.Username, builder.Password, builder.Database));
        Assert.Equal((SslMode.VerifyFull, "s1", "app"), (builder.SslMode, builder.SearchPath, builder.ApplicationName));
        parsed = JdbcConnections.Parse("jdbc:postgresql://h/db?sslmode=verify-ca")!;
        builder = new NpgsqlConnectionStringBuilder(JdbcConnections.PostgreSqlConnectionString(parsed, parsed.Hosts[0], "u", "p"));
        Assert.Equal((SslMode.VerifyCA, "db"), (builder.SslMode, builder.Database));
        parsed = JdbcConnections.Parse("jdbc:postgresql://h/db?sslmode=bogus")!;
        Assert.ThrowsAny<ArgumentException>(() => JdbcConnections.PostgreSqlConnectionString(parsed, parsed.Hosts[0], "u", "p"));
    }

    [Fact]
    public void SqlServerConnectionString()
    {
        var parsed = JdbcConnections.Parse("jdbc:sqlserver://h:1444;databaseName=db;Encrypt=false")!;
        var builder = new SqlConnectionStringBuilder(JdbcConnections.SqlServerConnectionString(parsed, parsed.Hosts[0], "u;s", "p\"w"));
        Assert.Equal(("tcp:h,1444", "db", "u;s", "p\"w", false), (builder.DataSource, builder.InitialCatalog, builder.UserID, builder.Password, builder.Pooling));
        Assert.Equal((SqlConnectionEncryptOption.Optional, false), (builder.Encrypt, builder.TrustServerCertificate));
        parsed = JdbcConnections.Parse("jdbc:sqlserver://h;trustServerCertificate=true")!;
        builder = new SqlConnectionStringBuilder(JdbcConnections.SqlServerConnectionString(parsed, parsed.Hosts[0], "u", "p"));
        Assert.Equal((SqlConnectionEncryptOption.Mandatory, true), (builder.Encrypt, builder.TrustServerCertificate));
    }

    [Fact]
    public void MasterConfig()
    {
        var config = MasterDataSource.FromDatabaseUrl(
            "mysql://ro%20ot:secret-pw@127.0.0.1:3306/yudao?charset=utf8mb4&tls=custom&password=leak&timezone=Asia%2FShanghai").Config;
        Assert.NotNull(config);
        Assert.Equal((MasterDataSource.IdMaster, "master", "ro ot", (string?)null, (DateTime?)null),
            (config.Id, config.Name, config.Username, config.Password, config.CreateTime));
        Assert.Equal("jdbc:mysql://127.0.0.1:3306/yudao?charset=utf8mb4&timezone=Asia%2FShanghai", config.Url);
        Assert.Equal("jdbc:mysql://h/db", MasterDataSource.FromDatabaseUrl("mysql://u:p@h/db").Config!.Url);
        // PostgreSQL 主库：postgres:// 与 postgresql:// 都转成 jdbc:postgresql://，参数同一份白名单
        var postgres = MasterDataSource.FromDatabaseUrl("postgres://pg:secret-pw@127.0.0.1:5432/yudao?sslmode=disable&password=leak").Config!;
        Assert.Equal(("jdbc:postgresql://127.0.0.1:5432/yudao?sslmode=disable", "pg"), (postgres.Url, postgres.Username));
        Assert.Equal("jdbc:postgresql://h/db", MasterDataSource.FromDatabaseUrl("postgresql://u:p@h/db").Config!.Url);
        var sqlServer = MasterDataSource.FromDatabaseUrl(
            "sqlserver://sa:secret-pw@127.0.0.1:1433/yu%20dao?encrypt=true&trustServerCertificate=true&password=leak").Config!;
        Assert.Equal(("jdbc:sqlserver://127.0.0.1:1433;databaseName=yu dao;encrypt=true;trustServerCertificate=true", "sa"),
            (sqlServer.Url, sqlServer.Username));
        foreach (var raw in new[] { "", "oracle://u:p@h/db", "mysql:///db", "::" })
        {
            Assert.Null(MasterDataSource.FromDatabaseUrl(raw).Config);
        }
    }

    /// <summary>不支持的地址直接失败；连不上的端口在超时之内失败。</summary>
    [Fact]
    public async Task UnsupportedAndUnreachable()
    {
        Assert.False(await JdbcConnections.IsConnectionOkAsync("jdbc:oracle:thin:@127.0.0.1:1521:xe", "u", "p"));
        var watch = Stopwatch.StartNew();
        foreach (var raw in new[] { "jdbc:mysql://127.0.0.1:1/x", "jdbc:postgresql://127.0.0.1:1/x" })
        {
            Assert.False(await JdbcConnections.IsConnectionOkAsync(raw, "u", "p"));
        }
        Assert.True(watch.Elapsed < 2 * JdbcConnections.ConnectTimeout, $"连不上的地址耗时 {watch.Elapsed}");
    }
}
