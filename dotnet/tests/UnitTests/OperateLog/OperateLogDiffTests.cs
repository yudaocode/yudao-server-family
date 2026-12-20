using Xunit;
using Yudao.Framework.Common.Util;
using Yudao.Framework.OperateLog;

namespace Yudao.UnitTests.OperateLog;

/// <summary>
/// mzt-biz-log 默认差异模板：修改、旧值为空、新值为空、集合增删；字段按 Java 属性名字母序，用「；」分隔。
/// </summary>
public class OperateLogDiffTests
{
    [Fact]
    public void ScalarChangesSortedByPropertyName()
    {
        var diff = new OperateLogDiff()
            .Scalar("name", "角色名称", "a", "b")
            .Scalar("code", "角色标志", "x", "x")
            .Scalar("sort", "显示顺序", "1", "2")
            .Scalar("remark", "备注", "旧", null)
            .Scalar("email", "邮箱", null, "e@x.com");
        Assert.Equal("【邮箱】从【空】修改为【e@x.com】；【角色名称】从【a】修改为【b】；删除了【备注】：【旧】；【显示顺序】从【1】修改为【2】",
            diff.ToString());
    }

    [Fact]
    public void NoChangeIsEmpty() =>
        Assert.Equal("", new OperateLogDiff().Scalar("name", "名称", "a", "a").Scalar("remark", "备注", null, null).ToString());

    [Fact]
    public void ShownValuesAndSets()
    {
        var diff = new OperateLogDiff()
            .ScalarShown("deptId", "部门", "1", "2", "研发", "测试")
            .Set("postIds", "岗位", ["董事长", "CEO"], [])
            .Set("roleIds", "角色", ["a"], ["b"])
            .Set("menuIds", "菜单", [], ["m"])
            .Set("tags", "标签", [""], []);
        Assert.Equal("【部门】从【研发】修改为【测试】；【菜单】删除了【m】；【岗位】添加了【董事长，CEO】；【角色】添加了【a】删除了【b】",
            diff.ToString());
    }
}

/// <summary>
/// Java HashSet&lt;Long&gt; 的遍历顺序：按 spread(hashCode) 的桶序，同桶保持插入顺序，超过 0.75 负载时扩容。
/// </summary>
public class HashSetUtilsTests
{
    [Fact]
    public void BucketOrderWithInsertionOrderInsideBucket() =>
        Assert.Equal([17L, 1L, 2L], HashSetUtils.Order([17, 2, 1, 17]));

    [Fact]
    public void ResizesAfterLoadFactor()
    {
        // 13 个元素超过 16 * 0.75，容量扩到 32：16 与 0 不再同桶
        long[] values = [16, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];
        Assert.Equal([0L, 1L, 2L, 3L, 4L, 5L, 6L, 7L, 8L, 9L, 10L, 11L, 16L], HashSetUtils.Order(values));
        Assert.Equal([16L, 0L, 1L], HashSetUtils.Order([16, 0, 1]));
    }

    [Fact]
    public void LargeAndNegativeValuesUseLongHashCode() =>
        // Long#hashCode：(int)(v ^ (v >>> 32))；-1 的 hashCode 为 0，2^32 的为 1
        Assert.Equal([-1L, 4_294_967_296L], HashSetUtils.Order([4_294_967_296L, -1L]));
}
