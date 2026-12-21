using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.Protection;

namespace Yudao.UnitTests.Protection;

/// <summary>
/// Key 生成的公共部分：MD5、方法参数拼接（Java <c>StrUtils#joinMethodArgs</c> 的对应）与时间单位换算。
/// </summary>
public class ProtectionKeysTests
{
    private enum Color
    {
        Red,
        Blue,
    }

    [Fact]
    public void Md5MatchesKnownVectors()
    {
        Assert.Equal("d41d8cd98f00b204e9800998ecf8427e", ProtectionKeys.Md5(""));
        Assert.Equal("5d41402abc4b2a76b9719d911017c592", ProtectionKeys.Md5("hello"));
        Assert.Equal("9e107d9d372bb6826bd81d3542a419d6", ProtectionKeys.Md5("The quick brown fox jumps over the lazy dog"));
    }

    [Fact]
    public void JoinArgsUsesCommaAndEmptyForNull()
    {
        Assert.Equal("", ProtectionKeys.JoinArgs([]));
        Assert.Equal("a,1,,true", ProtectionKeys.JoinArgs(["a", 1, null, true]));
        Assert.Equal(",", ProtectionKeys.JoinArgs([null, null]));
    }

    [Fact]
    public void JoinArgsExcludesRequestResponseFilesAndStreams()
    {
        using var stream = new MemoryStream();
        var args = new object?[] { new DefaultHttpContext(), "keep", new DefaultHttpContext().Request, CancellationToken.None, stream };
        Assert.Equal(",keep,,,", ProtectionKeys.JoinArgs(args));
    }

    [Fact]
    public void JoinArgsFormatsScalarsWithInvariantCulture()
    {
        Assert.Equal("1.5,10,x,Blue", ProtectionKeys.JoinArgs([1.5, 10L, 'x', Color.Blue]));
        Assert.Equal("2024-01-02T03:04:05.0000000Z", ProtectionKeys.JoinArgs([new DateTime(2024, 1, 2, 3, 4, 5, DateTimeKind.Utc)]));
        Assert.Equal("12345678-1234-1234-1234-123456789abc", ProtectionKeys.JoinArgs([Guid.Parse("12345678-1234-1234-1234-123456789abc")]));
    }

    [Fact]
    public void JoinArgsFormatsCollectionsLikeJava()
    {
        Assert.Equal("[1, 2]", ProtectionKeys.JoinArgs([new List<int> { 1, 2 }]));
        Assert.Equal("[a, null]", ProtectionKeys.JoinArgs([new List<string?> { "a", null }]));
        Assert.Equal("[]", ProtectionKeys.JoinArgs([Array.Empty<int>()]));
    }

    [Fact]
    public void JoinArgsSortsDictionaryEntriesForStableKeys()
    {
        var first = new Dictionary<string, int> { ["b"] = 2, ["a"] = 1 };
        var second = new Dictionary<string, int> { ["a"] = 1, ["b"] = 2 };
        Assert.Equal("{a=1, b=2}", ProtectionKeys.JoinArgs([first]));
        Assert.Equal(ProtectionKeys.JoinArgs([first]), ProtectionKeys.JoinArgs([second]));
    }

    private sealed class Plain
    {
        public string Name { get; init; } = "";

        public int Age { get; init; }

        public Plain? Inner { get; init; }
    }

    private sealed class WithToString
    {
        public override string ToString() => "custom";
    }

    private sealed record Rec(string A, int B);

    private sealed class Node
    {
        public Node? Next { get; set; }
    }

    [Fact]
    public void JoinArgsUsesPropertiesWhenToStringIsNotOverridden()
    {
        var plain = new Plain { Name = "n", Age = 3, Inner = new Plain { Name = "i" } };
        Assert.Equal("Plain{Age=3, Inner=Plain{Age=0, Inner=null, Name=i}, Name=n}", ProtectionKeys.JoinArgs([plain]));
        Assert.Equal("custom", ProtectionKeys.JoinArgs([new WithToString()]));
        Assert.Equal("Rec { A = x, B = 2 }", ProtectionKeys.JoinArgs([new Rec("x", 2)]));
    }

    [Fact]
    public void JoinArgsDistinguishesDifferentObjectsOfTheSameType()
    {
        Assert.NotEqual(
            ProtectionKeys.JoinArgs([new Plain { Name = "a" }]),
            ProtectionKeys.JoinArgs([new Plain { Name = "b" }]));
    }

    [Fact]
    public void JoinArgsStopsAtCyclicGraphs()
    {
        var node = new Node();
        node.Next = node;
        var text = ProtectionKeys.JoinArgs([node]);
        Assert.Contains("...", text, StringComparison.Ordinal);
        Assert.Equal(text, ProtectionKeys.JoinArgs([node]));
    }

    [Fact]
    public void CurrentNodeIsHostAddressAtProcessId()
    {
        Assert.EndsWith("@" + Environment.ProcessId, ProtectionKeys.CurrentNode, StringComparison.Ordinal);
        Assert.NotEmpty(ProtectionKeys.HostAddress());
    }

    [Theory]
    [InlineData(TimeUnit.Seconds, 5L, 5L)]
    [InlineData(TimeUnit.Minutes, 2L, 120L)]
    [InlineData(TimeUnit.Hours, 1L, 3600L)]
    [InlineData(TimeUnit.Days, 1L, 86400L)]
    [InlineData(TimeUnit.Milliseconds, 1500L, 1L)]
    [InlineData(TimeUnit.Milliseconds, 999L, 0L)]
    [InlineData(TimeUnit.Milliseconds, -1500L, -1L)]
    [InlineData(TimeUnit.Microseconds, 2_500_000L, 2L)]
    [InlineData(TimeUnit.Nanoseconds, 2_000_000_000L, 2L)]
    [InlineData(TimeUnit.Days, long.MaxValue, long.MaxValue)]
    [InlineData(TimeUnit.Days, long.MinValue, long.MinValue)]
    public void ToSecondsTruncatesTowardZeroAndSaturates(TimeUnit unit, long duration, long expected) =>
        Assert.Equal(expected, unit.ToSeconds(duration));

    [Theory]
    [InlineData(TimeUnit.Seconds, 3L, 3000L)]
    [InlineData(TimeUnit.Minutes, 1L, 60_000L)]
    [InlineData(TimeUnit.Milliseconds, 7L, 7L)]
    [InlineData(TimeUnit.Microseconds, 2500L, 2L)]
    [InlineData(TimeUnit.Nanoseconds, 1_999_999L, 1L)]
    [InlineData(TimeUnit.Seconds, -1L, -1000L)]
    [InlineData(TimeUnit.Seconds, long.MaxValue, long.MaxValue)]
    public void ToMillisTruncatesTowardZeroAndSaturates(TimeUnit unit, long duration, long expected) =>
        Assert.Equal(expected, unit.ToMillis(duration));

    [Fact]
    public void UnknownTimeUnitIsRejected() =>
        Assert.Throws<ArgumentOutOfRangeException>(() => { _ = ((TimeUnit)99).ToSeconds(1); });
}
