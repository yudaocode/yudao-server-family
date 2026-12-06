using System.Text;
using Xunit;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 集合字段的 null 成员：元素声明为 long? 时保留（空串与 "null" 同样得到 null，按 Jackson 盒装 Long），声明为 long 时按系统异常拒绝。
/// </summary>
public class JavaJsonBodyNullableMembersTests
{
    public sealed class Sample
    {
        public List<long?>? Kept { get; set; } = [];

        public List<long>? Strict { get; set; }
    }

    private static Sample Read(string json) => (Sample)JavaJsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes(json));

    [Fact]
    public void NullableMembersAreKept()
    {
        var sample = Read("""{"kept":[null,"",1,"2","null"]}""");
        Assert.Equal([null, null, 1L, 2L, null], sample.Kept!);
    }

    [Fact]
    public void ExplicitNullAndMissing()
    {
        Assert.Null(Read("""{"kept":null}""").Kept);
        Assert.Empty(Read("{}").Kept!);
    }

    [Fact]
    public void NonNullableMembersRejectNull() =>
        Assert.Throws<InvalidOperationException>(() => Read("""{"strict":[1,null]}"""));
}
