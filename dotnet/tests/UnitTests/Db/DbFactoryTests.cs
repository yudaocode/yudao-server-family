using Microsoft.Data.SqlClient;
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
    [InlineData("sqlserver://u:p@h/db", DbDialect.SqlServer)]
    public void DialectFollowsScheme(string url, DbDialect dialect)
    {
        var (dbType, connectionType) = dialect switch
        {
            DbDialect.PostgreSql => (SqlSugar.DbType.PostgreSQL, typeof(NpgsqlConnection)),
            DbDialect.SqlServer => (SqlSugar.DbType.SqlServer, typeof(SqlConnection)),
            _ => (SqlSugar.DbType.MySql, typeof(MySqlConnection)),
        };
        var factory = DbFactory.FromUrl(url, 2);
        Assert.Equal(dialect, factory.Dialect);
        Assert.Equal(dialect, factory.Create().Dialect());
        Assert.Equal(dbType, factory.Create().CurrentConnectionConfig.DbType);
        using var connection = factory.CreateConnection();
        Assert.IsType(connectionType, connection);
    }

    [Fact]
    public void SqlServerConnectionString()
    {
        var builder = new SqlConnectionStringBuilder(DbFactory.SqlServerConnectionString("sqlserver://u:p%40%3Bss@db.local:1444/yudao", 4));
        Assert.Equal(("tcp:db.local,1444", "yudao", "u", "p@;ss", 4),
            (builder.DataSource, builder.InitialCatalog, builder.UserID, builder.Password, builder.MaxPoolSize));
        Assert.Equal((SqlConnectionEncryptOption.Mandatory, false), (builder.Encrypt, builder.TrustServerCertificate));
        builder = new SqlConnectionStringBuilder(DbFactory.SqlServerConnectionString(
            "sqlserver://u:p@[::1]/db?encrypt=false&trustServerCertificate=true&applicationName=yudao%20dotnet", 1));
        Assert.Equal(("tcp:::1,1433", SqlConnectionEncryptOption.Optional, true, "yudao dotnet"),
            (builder.DataSource, builder.Encrypt, builder.TrustServerCertificate, builder.ApplicationName));
        Assert.Throws<FormatException>(() => DbFactory.SqlServerConnectionString("sqlserver://u:p@h/db?encrypt=bogus", 1));
        Assert.Throws<FormatException>(() => DbFactory.SqlServerConnectionString("sqlserver://u:p@h/db?instanceName=x", 1));
        Assert.Throws<FormatException>(() => DbFactory.SqlServerConnectionString("sqlserver://u:p@h/", 1));
    }

    /// <summary>时间参数按 datetime2 下发，不丢 100 纳秒位；其它参数不动。</summary>
    [Fact]
    public void SqlServerDateTimeParametersUseDateTime2()
    {
        var time = new SqlSugar.SugarParameter("@a", new DateTime(2026, 1, 2, 3, 4, 5).AddTicks(1234567));
        var text = new SqlSugar.SugarParameter("@b", "中文");
        var textType = text.DbType;
        DbFactory.UseDateTime2Parameters([time, text]);
        Assert.Equal((System.Data.DbType.DateTime2, textType), (time.DbType, text.DbType));
        DbFactory.UseDateTime2Parameters(null);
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
        Assert.True(builder.Pooling);
        Assert.False(new NpgsqlConnectionStringBuilder(DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?pooling=false", 1)).Pooling);
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?pooling=bogus", 1));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?sslmode=bogus", 1));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/db?search_path=x", 1));
        Assert.Throws<FormatException>(() => DbFactory.PostgreSqlConnectionString("postgres://u:p@h/", 1));
    }

    [Fact]
    public void FindInSetFollowsDialect()
    {
        // 模板取自 Java DbTypeEnum：MY_SQL、POSTGRE_SQL、SQL_SERVER
        Assert.Equal("CHARINDEX(',' + CAST(@w AS varchar(255)) + ',', ',' + websites + ',') > 0",
            DbFactory.FromUrl("sqlserver://u:p@h/db", 1).Create().FindInSet("@w", "websites"));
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

    /// <summary>
    /// 取锁结果三分：MySqlConnector 读 GET_LOCK 为 long 1 / 0 / DBNull（NULL 是数据库出错，不是锁忙），Npgsql 读 pg_try_advisory_xact_lock 为 bool；
    /// 其它整数类型照值判断，0、1 以外的值与非数值都按出错。
    /// </summary>
    [Fact]
    public void NamedLockResultDistinguishesAcquiredBusyAndError()
    {
        foreach (var acquired in new object[] { 1L, 1, (short)1, (sbyte)1, (byte)1, 1UL, 1u, (ushort)1, 1m, true })
        {
            Assert.True(DbNamedLock.Interpret(acquired), acquired.GetType().Name);
        }
        foreach (var busy in new object[] { 0L, 0, (short)0, (sbyte)0, (byte)0, 0UL, 0u, (ushort)0, 0m, false })
        {
            Assert.False(DbNamedLock.Interpret(busy), busy.GetType().Name);
        }
        foreach (var error in new object?[] { null, DBNull.Value, 2L, -1L, 0.5m, "1", "0", 1.0d })
        {
            Assert.Null(DbNamedLock.Interpret(error));
        }

        static Exception Busy() => new TimeoutException("busy");
        DbNamedLock.EnsureAcquired(1L, Busy);
        DbNamedLock.EnsureAcquired(true, Busy);
        Assert.Throws<TimeoutException>(() => DbNamedLock.EnsureAcquired(0L, Busy));
        Assert.Throws<TimeoutException>(() => DbNamedLock.EnsureAcquired(false, Busy));
        Assert.Equal("数据库命名锁取锁失败：数据库返回 NULL",
            Assert.Throws<InvalidOperationException>(() => DbNamedLock.EnsureAcquired(DBNull.Value, Busy)).Message);
        Assert.Equal("数据库命名锁取锁失败：数据库返回 NULL",
            Assert.Throws<InvalidOperationException>(() => DbNamedLock.EnsureAcquired(null, Busy)).Message);
        Assert.Equal("数据库命名锁取锁失败：数据库返回 Int64 2",
            Assert.Throws<InvalidOperationException>(() => DbNamedLock.EnsureAcquired(2L, Busy)).Message);

        // sp_getapplock：0 立即取到、1 等待后取到、-1 锁忙，其余负数是取消、死锁、参数错误
        DbNamedLock.EnsureSqlServerAcquired(0, Busy);
        DbNamedLock.EnsureSqlServerAcquired(1, Busy);
        Assert.Throws<TimeoutException>(() => DbNamedLock.EnsureSqlServerAcquired(-1, Busy));
        foreach (var error in new object?[] { -2, -3, -999, null, DBNull.Value })
        {
            Assert.Throws<InvalidOperationException>(() => DbNamedLock.EnsureSqlServerAcquired(error, Busy));
        }
    }
}
