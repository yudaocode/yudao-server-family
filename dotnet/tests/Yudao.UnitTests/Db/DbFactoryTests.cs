using MySqlConnector;
using Npgsql;
using Xunit;
using Yudao.Framework.Db;

namespace Yudao.UnitTests.Db;

/// <summary>
/// 连接串：UPDATE 返回匹配行数（UseAffectedRows=false 显式写入），用户修改的范围外判断与错误日志处理状态的条件更新依赖它；
/// 主库地址按协议选方言；地址解析失败不回显原地址。
/// </summary>
public class DbFactoryTests
{
    [Fact]
    public void ConnectionStringPinsFoundRows()
    {
        var connectionString = DbFactory.MySqlConnectionString("mysql://u:p%40ss@db.local:3307/yudao", 3);
        var builder = new MySqlConnectionStringBuilder(connectionString);
        Assert.True(builder.ContainsKey("UseAffectedRows"));
        Assert.False(builder.UseAffectedRows);
        Assert.Equal(("db.local", 3307u, "yudao", "u", "p@ss", 3u),
            (builder.Server, builder.Port, builder.Database, builder.UserID, builder.Password, builder.MaximumPoolSize));
    }

    [Fact]
    public void InvalidUrlDoesNotEchoPassword()
    {
        var error = Assert.Throws<FormatException>(() => DbFactory.MySqlConnectionString("postgres://u:secret-pass@h/db", 1));
        Assert.DoesNotContain("secret-pass", error.Message, StringComparison.Ordinal);
        error = Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("mysql://u:secret-pass@h/db", 1));
        Assert.DoesNotContain("secret-pass", error.Message, StringComparison.Ordinal);
        error = Assert.Throws<FormatException>(() => DbFactory.FromUrl("oracle://u:secret-pass@h/db", 1));
        Assert.DoesNotContain("secret-pass", error.Message, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData("mysql://u:p@h/db", DbDialect.MySql)]
    [InlineData("postgres://u:p@h/db", DbDialect.PostgreSql)]
    [InlineData("postgresql://u:p@h/db", DbDialect.PostgreSql)]
    public void DialectFollowsScheme(string url, DbDialect dialect)
    {
        var factory = DbFactory.FromUrl(url, 2);
        Assert.Equal(dialect, factory.Dialect);
        Assert.Equal(dialect == DbDialect.PostgreSql ? SqlSugar.DbType.PostgreSQL : SqlSugar.DbType.MySql,
            factory.Create().CurrentConnectionConfig.DbType);
        using var connection = factory.CreateConnection();
        Assert.IsType(dialect == DbDialect.PostgreSql ? typeof(NpgsqlConnection) : typeof(MySqlConnection), connection);
    }

    [Fact]
    public void PostgreSqlConnectionString()
    {
        var builder = new NpgsqlConnectionStringBuilder(DbFactory.PostgreSqlConnectionString("postgres://u:p%40ss@db.local:5433/yudao", 4));
        Assert.Equal(("db.local", 5433, "yudao", "u", "p@ss", 4, SslMode.Prefer),
            (builder.Host, builder.Port, builder.Database, builder.Username, builder.Password, builder.MaxPoolSize, builder.SslMode));
        builder = new NpgsqlConnectionStringBuilder(DbFactory.PostgreSqlConnectionString(
            "postgresql://u:p@h/db?sslmode=verify-full&application_name=yudao%20dotnet", 1));
        Assert.Equal((5432, SslMode.VerifyFull, "yudao dotnet"), (builder.Port, builder.SslMode, builder.ApplicationName));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?sslmode=bogus", 1));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?search_path=x", 1));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/", 1));
    }

    [Fact]
    public void FindInSetFollowsDialect()
    {
        // 模板取自 Java DbTypeEnum：MY_SQL、POSTGRE_SQL
        Assert.Equal("FIND_IN_SET(@w, websites) <> 0", DbFactory.FromUrl("mysql://u:p@h/db", 1).Create().FindInSet("@w", "websites"));
        Assert.Equal("POSITION(',' || CAST(@w AS VARCHAR) || ',' IN ',' || websites || ',') > 0",
            DbFactory.FromUrl("postgres://u:p@h/db", 1).Create().FindInSet("@w", "websites"));
    }

    [Fact]
    public void UnpooledConnectionKeepsTargetWithoutPooling()
    {
        using var mysqlConnection = DbFactory.FromUrl("mysql://u:p@db.local:3307/yudao", 4).CreateUnpooledConnection();
        var mysql = new MySqlConnectionStringBuilder(mysqlConnection.ConnectionString);
        Assert.Equal(("db.local", 3307u, "yudao", false), (mysql.Server, mysql.Port, mysql.Database, mysql.Pooling));
        using var postgresConnection = DbFactory.FromUrl("postgres://u:p@db.local:5433/yudao", 4).CreateUnpooledConnection();
        var postgres = new NpgsqlConnectionStringBuilder(postgresConnection.ConnectionString);
        Assert.Equal(("db.local", 5433, "yudao", false), (postgres.Host, postgres.Port, postgres.Database, postgres.Pooling));
    }

    [Fact]
    public void MySqlLockNameFitsSixtyFourCharacters()
    {
        Assert.Equal("sms_code_send_lock:13900000000", DbNamedLock.MySqlName("sms_code_send_lock:13900000000"));
        var exact = new string('a', 64);
        Assert.Equal(exact, DbNamedLock.MySqlName(exact));
        var hashed = DbNamedLock.MySqlName(new string('a', 65));
        Assert.Equal(64, hashed.Length);
        Assert.StartsWith("sha256:", hashed, StringComparison.Ordinal);
        Assert.NotEqual(hashed, DbNamedLock.MySqlName(new string('b', 65)));
    }
}
