using MySqlConnector;
using Xunit;
using Yudao.Framework.Db;

namespace Yudao.UnitTests.Db;

/// <summary>
/// 连接串：UPDATE 返回匹配行数（UseAffectedRows=false 显式写入），用户修改的范围外判断与错误日志处理状态的条件更新依赖它；
/// 地址解析失败不回显原地址。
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
    }
}
