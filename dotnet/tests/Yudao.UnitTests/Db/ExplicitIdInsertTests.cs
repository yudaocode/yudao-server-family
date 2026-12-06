using Xunit;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;

namespace Yudao.UnitTests.Db;

/// <summary>
/// 请求带编号的插入：生成的 INSERT 要带主键列（MyBatis-Plus 自增主键非 null 时写入该列），且照样跳过值为 null 的列。
/// 只生成 SQL，不连库。
/// </summary>
public class ExplicitIdInsertTests
{
    private static readonly DbFactory Factory = new("Server=127.0.0.1;Port=1;Database=x;User ID=x;Password=x");

    [Fact]
    public void ExplicitIdInsertIncludesPrimaryKeyAndSkipsNulls()
    {
        var row = new ConfigDO { Id = 4242, Category = "c", Name = "n", ConfigKey = "k", Value = "v", Visible = true, Type = 2 };
        var sql = TenantQueries.ExplicitIdInsertable(Factory.Create(), row).ToSql().Key;
        Assert.Contains("`id`", sql, StringComparison.Ordinal);
        Assert.DoesNotContain("`remark`", sql, StringComparison.Ordinal);
        Assert.DoesNotContain("`creator`", sql, StringComparison.Ordinal);
    }
}
