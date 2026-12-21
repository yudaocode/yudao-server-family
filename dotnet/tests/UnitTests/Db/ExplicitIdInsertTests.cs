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
        // 匿名写入的 creator、updater 默认取列默认值空串（e2e test_infra_apilog 访问日志、test_auth_register_qrcode 注册用户）
        Assert.DoesNotContain("`creator`", sql, StringComparison.Ordinal);
        Assert.DoesNotContain("`updater`", sql, StringComparison.Ordinal);
    }

    /// <summary>登录日志与 OAuth2 令牌：匿名时 creator、updater 照写 SQL NULL（e2e test_token_audit_fields 等，Java 9be291b8 双库实跑），其余 null 列仍跳过。</summary>
    [Fact]
    public void NullAuditInsertKeepsAuditColumns()
    {
        var row = new ConfigDO { Id = 4242, Category = "c", Name = "n", ConfigKey = "k", Value = "v", Visible = true, Type = 2 };
        var sql = TenantQueries.NullSkippingInsertable(Factory.Create(), row, offIdentity: true, nullAudit: true).ToSql().Key;
        Assert.Contains("`creator`", sql, StringComparison.Ordinal);
        Assert.Contains("`updater`", sql, StringComparison.Ordinal);
        Assert.DoesNotContain("`remark`", sql, StringComparison.Ordinal);
    }

    /// <summary>PostgreSQL 主键序列照 Java 9be291b 的 @KeySequence：刷新令牌与访问令牌共用 system_oauth2_access_token_seq，其它表按表名。</summary>
    [Fact]
    public void SequenceNameFollowsJavaKeySequence()
    {
        Assert.Equal("system_oauth2_access_token_seq", TenantQueries.SequenceName("system_oauth2_refresh_token"));
        Assert.Equal("system_oauth2_access_token_seq", TenantQueries.SequenceName("system_oauth2_access_token"));
        Assert.Equal("system_users_seq", TenantQueries.SequenceName("system_users"));
        Assert.Equal("system_sms_code_seq", TenantQueries.SequenceName("system_sms_code"));
        Assert.Equal("infra_api_access_log_seq", TenantQueries.SequenceName("infra_api_access_log"));
    }
}
