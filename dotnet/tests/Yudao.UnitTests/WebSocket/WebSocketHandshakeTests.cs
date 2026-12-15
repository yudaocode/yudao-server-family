using Xunit;
using Yudao.Framework.WebSocket;

namespace Yudao.UnitTests.WebSocket;

/// <summary>
/// WebSocket 握手的 Connection 判断（HttpHeaders#getConnection 拆分后含 Upgrade 或 upgrade，区分大小写）。
/// </summary>
public class WebSocketHandshakeTests
{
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
