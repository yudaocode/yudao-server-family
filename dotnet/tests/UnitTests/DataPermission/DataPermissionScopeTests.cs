using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Security;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.DataPermission;

/// <summary>
/// DeptDataPermissionRule 的条件形态：部门 IN 与本人条件取并集，都没有时恒为假；全部数据与忽略不加条件。
/// </summary>
public class DataPermissionScopeTests
{
    [Fact]
    public void AllAndIgnoreAddNoCondition()
    {
        Assert.Null(DataPermissionScope.Of(7, DeptDataPermissionResp.AllData).Condition("dept_id", "id"));
        var ignore = DataPermissionScope.Ignore("未登录");
        Assert.Null(ignore.Condition("dept_id", "id"));
        Assert.True(ignore.IsIgnore);
        Assert.True(ignore.AllowsNullDept);
        Assert.True(ignore.AllowsDept(99));
    }

    /// <summary>管理员已登录却没有租户上下文时按系统异常，不放开数据范围；未登录、非管理员时规则不生效。</summary>
    [Fact]
    public async Task MissingTenantDoesNotOpenTheScope()
    {
        static DefaultHttpContext Context(int? userType)
        {
            var context = new DefaultHttpContext();
            if (userType is { } type)
            {
                RequestSecurityState.Of(context).User = new LoginUser { Id = 7, UserType = type, TenantId = 1, ExpiresTime = DateTime.UnixEpoch };
            }
            return context;
        }
        Assert.True((await Context(null).GetDataScopeAsync()).IsIgnore);
        Assert.True((await Context(UserType.Member).GetDataScopeAsync()).IsIgnore);
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => Context(UserType.Admin).GetDataScopeAsync());
        Assert.Contains("没有租户上下文", error.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void DeptAndSelfAreCombinedWithOr()
    {
        var scope = DataPermissionScope.Of(7, new DeptDataPermissionResp(false, true, [10, 11]));
        Assert.Equal("(dept_id IN (10,11) OR id = 7)", scope.Condition("dept_id", "id"));
        // 部门表没有本人列：只剩部门条件
        Assert.Equal("id IN (10,11)", scope.Condition("id", null));
        Assert.True(scope.AllowsDept(10));
        Assert.False(scope.AllowsDept(12));
        Assert.False(scope.AllowsNullDept);
    }

    [Fact]
    public void SelfOnlyOnDeptTableIsAlwaysFalse()
    {
        var scope = DataPermissionScope.Of(7, new DeptDataPermissionResp(false, true, []));
        Assert.Equal("id = 7", scope.Condition("dept_id", "id"));
        Assert.Equal("1 = 0", scope.Condition("id", null));
        Assert.Equal("1 = 0", DataPermissionScope.Of(7, new DeptDataPermissionResp(false, false, [])).Condition("dept_id", "id"));
    }
}
