using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using Xunit;
using Yudao.Framework.WebSocket;

namespace Yudao.UnitTests.WebSocket;

/// <summary>
/// 无效 UTF-8 文本帧的关闭：ManagedWebSocket 以 1007 关闭、不带原因，升级流把这个关闭帧改写为带 Tomcat 原因的关闭帧，其余帧原样写出。
/// </summary>
public class InvalidUtf8CloseReasonTests
{
    [Fact]
    public async Task InvalidUtf8CloseCarriesTomcatReason()
    {
        var cancel = TestContext.Current.CancellationToken;
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        using var clientTcp = new TcpClient();
        await clientTcp.ConnectAsync(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port, cancel);
        using var serverTcp = await listener.AcceptTcpClientAsync(cancel);
        await using var serverStream = new InvalidUtf8CloseReasonStream(serverTcp.GetStream());
        using var server = global::System.Net.WebSockets.WebSocket.CreateFromStream(serverStream,
            new WebSocketCreationOptions { IsServer = true, KeepAliveInterval = TimeSpan.Zero });
        using var client = global::System.Net.WebSockets.WebSocket.CreateFromStream(clientTcp.GetStream(),
            new WebSocketCreationOptions { IsServer = false, KeepAliveInterval = TimeSpan.Zero });

        // 普通文本照常往返
        await server.SendAsync("pong"u8.ToArray(), WebSocketMessageType.Text, true, cancel);
        var buffer = new byte[256];
        var pong = await client.ReceiveAsync(buffer, cancel);
        Assert.Equal("pong", global::System.Text.Encoding.UTF8.GetString(buffer, 0, pong.Count));

        await client.SendAsync(new byte[] { 0xFF, 0xFE }, WebSocketMessageType.Text, true, cancel);
        var receive = Assert.ThrowsAsync<WebSocketException>(async () => await server.ReceiveAsync(new byte[16], cancel));
        var closed = await client.ReceiveAsync(buffer, cancel);
        Assert.Equal(WebSocketMessageType.Close, closed.MessageType);
        Assert.Equal(WebSocketCloseStatus.InvalidPayloadData, client.CloseStatus);
        Assert.Equal(InvalidUtf8CloseReasonStream.Reason, client.CloseStatusDescription);
        Assert.False(receive.IsCompleted);
        await client.CloseOutputAsync(WebSocketCloseStatus.InvalidPayloadData, "", cancel);
        await receive;
    }

    [Fact]
    public void OtherFramesAreWrittenUnchanged()
    {
        byte[] normalClose = [0x88, 0x02, 0x03, 0xE8];
        Assert.Same(normalClose, GetArray(InvalidUtf8CloseReasonStream.Rewrite(normalClose)));
        byte[] text = [0x81, 0x04, 0x03, 0xEF, 0x00, 0x00];
        Assert.Same(text, GetArray(InvalidUtf8CloseReasonStream.Rewrite(text)));
    }

    private static byte[]? GetArray(ReadOnlyMemory<byte> memory) =>
        global::System.Runtime.InteropServices.MemoryMarshal.TryGetArray(memory, out var segment) ? segment.Array : null;
}
