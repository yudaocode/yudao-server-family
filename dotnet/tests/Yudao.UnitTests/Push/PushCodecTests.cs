using System.Text;
using System.Text.Json;
using Xunit;
using Yudao.Framework.Push.Sse;
using Yudao.Framework.Push.WebSocket;

namespace Yudao.UnitTests.Push;

/// <summary>
/// SSE 帧的写法（Spring 6.2.19 SseEventBuilderImpl、SseEventEncoder）、时长环境变量与 WebSocket 握手的 Connection 判断。
/// </summary>
public class PushCodecTests
{
    private static readonly JsonSerializerOptions Json = new() { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    private static SseMessage Message(string? type, string eventId = "e1") =>
        new(null, 2, null, type, "{\"a\":1}", eventId, 1, 1_700_000_000_000);

    [Fact]
    public void EncodeMessageWritesEventIdAndSingleDataLine()
    {
        var frame = Encoding.UTF8.GetString(SseEventEncoder.EncodeMessage(Message("demo\r\n-type"), Json));
        Assert.Equal("event:demo-type\nid:e1\ndata:{\"type\":\"demo\\r\\n-type\",\"content\":\"{\\\"a\\\":1}\",\"eventId\":\"e1\","
            + "\"timestamp\":1700000000000}\n\n", frame);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" \t")]
    [InlineData("　")]
    [InlineData("\r\n")]
    public void BlankMessageTypeFallsBackToMessage(string? type)
    {
        var frame = Encoding.UTF8.GetString(SseEventEncoder.EncodeMessage(Message(type), Json));
        Assert.StartsWith("event:message\nid:e1\ndata:", frame, StringComparison.Ordinal);
    }

    [Fact]
    public void EncodeConnectedCloseAndHeartbeat()
    {
        Assert.Equal("retry:5000\nevent:connected\ndata:{\"connectionId\":\"sse:x\",\"heartbeatInterval\":25000,\"retryInterval\":5000,"
            + "\"serverTime\":42}\n\n", Encoding.UTF8.GetString(SseEventEncoder.EncodeConnected("sse:x", 25_000, 5_000, 42, Json)));
        Assert.Equal("event:close\ndata:{\"reason\":\"SHUTDOWN\",\"reconnect\":true,\"message\":\"服务端停机，请重连其它节点\"}\n\n",
            Encoding.UTF8.GetString(SseEventEncoder.EncodeClose(SseCloseReason.Shutdown, Json)));
        Assert.Equal(":ping 7\n\n", Encoding.UTF8.GetString(SseEventEncoder.EncodeHeartbeat(7)));
    }

    [Theory]
    [InlineData("25000", 25_000)]
    [InlineData("25s", 25_000)]
    [InlineData("500ms", 500)]
    [InlineData("1m30s", 90_000)]
    [InlineData("1.5s", 1_500)]
    [InlineData("2h", 7_200_000)]
    [InlineData(" 3s ", 3_000)]
    public void ParseDurationAcceptsMillisAndGoStyle(string value, long expected) =>
        Assert.Equal(TimeSpan.FromMilliseconds(expected), SseOptions.ParseDuration("X", value));

    [Theory]
    [InlineData("PT25S")]
    [InlineData("1d")]
    [InlineData("-5s")]
    [InlineData("s")]
    [InlineData("5 s")]
    public void ParseDurationRejectsOtherForms(string value) =>
        Assert.Throws<InvalidOperationException>(() => SseOptions.ParseDuration("X", value));

    [Fact]
    public void ValidateRejectsZeroDurationsAndFailures()
    {
        Assert.Throws<InvalidOperationException>(() => new SseOptions { HeartbeatInterval = TimeSpan.Zero }.Validate());
        Assert.Throws<InvalidOperationException>(() => new SseOptions { MaxSendFailures = 0 }.Validate());
        new SseOptions().Validate();
    }

    [Theory]
    [InlineData(true, "Upgrade")]
    [InlineData(true, "upgrade")]
    [InlineData(true, "keep-alive, Upgrade")]
    [InlineData(false, "UPGRADE")]
    [InlineData(false, "keep-alive")]
    [InlineData(false, null)]
    public void ConnectionUpgradeIsCaseSensitive(bool expected, string? header) =>
        Assert.Equal(expected, WebSocketHandler.ConnectionUpgrade([header]));
}
