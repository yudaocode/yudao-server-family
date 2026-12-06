using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using Xunit;

namespace Yudao.IntegrationTests;

/// <summary>
/// 通知公告与 WebSocket 推送。断言来源（Java 9be291b8）：NoticeController（push 先查公告、不存在按系统异常；transport 缺省 WEBSOCKET、
/// 区分大小写，其它值 400）、NoticeServiceImpl（更新 id 为 null 不写库）、JsonWebSocketMessageHandler（ping 回 pong）、
/// AbstractWebSocketMessageSender（信封 {type, content}）、NoticeDO 经 Jackson 的属性顺序。
/// </summary>
public sealed class NoticePushHttpTests(ServerFixture fixture)
{
    private Task<JsonElement> CallAsync(HttpMethod method, string url, string token, object? json = null) =>
        AdminSeed.CallAsync(fixture, method, "/system/notice" + url, token, json);

    private async Task<WebSocket> ConnectAsync(string token)
    {
        var client = fixture.PlainServer.CreateWebSocketClient();
        return await client.ConnectAsync(new Uri(fixture.PlainServer.BaseAddress, "infra/ws?token=" + Uri.EscapeDataString(token)), Http.Ct);
    }

    private static async Task SendAsync(WebSocket socket, string text) =>
        await socket.SendAsync(Encoding.UTF8.GetBytes(text), WebSocketMessageType.Text, true, Http.Ct);

    private static async Task<string> ReceiveAsync(WebSocket socket)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(Http.Ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        var buffer = new byte[64 * 1024];
        using var message = new MemoryStream();
        while (true)
        {
            var result = await socket.ReceiveAsync(buffer, timeout.Token);
            Assert.Equal(WebSocketMessageType.Text, result.MessageType);
            await message.WriteAsync(buffer.AsMemory(0, result.Count), timeout.Token);
            if (result.EndOfMessage)
            {
                return Encoding.UTF8.GetString(message.ToArray());
            }
        }
    }

    [Fact]
    public async Task CrudAndPushOverWebSocket()
    {
        var token = await AdminSeed.AdminTokenAsync(fixture);
        var title = "it 公告 " + AdminSeed.Tag();
        var id = Http.AssertSuccess(await CallAsync(HttpMethod.Post, "/create", token, new { title, type = 1, content = "<p>内容</p>" })).GetInt64();
        var got = Http.AssertSuccess(await CallAsync(HttpMethod.Get, $"/get?id={id}", token));
        Assert.Equal(["id", "title", "type", "content", "status", "createTime"], got.EnumerateObject().Select(property => property.Name));
        Assert.Equal(0, got.GetProperty("status").GetInt32());
        // id 为 null：不校验也不写库
        Http.AssertSuccess(await CallAsync(HttpMethod.Put, "/update", token, new { title = "不会写入", type = 2 }));
        Http.AssertError(await CallAsync(HttpMethod.Put, "/update", token, new { id = 999_999_999, title = "x", type = 1 }),
            1_002_008_001, "当前通知公告不存在");

        using var socket = await ConnectAsync(token);
        await SendAsync(socket, "ping");
        Assert.Equal("pong", await ReceiveAsync(socket));

        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, $"/push?id={id}", token)).GetBoolean());
        using (var envelope = JsonDocument.Parse(await ReceiveAsync(socket)))
        {
            Assert.Equal(["type", "content"], envelope.RootElement.EnumerateObject().Select(property => property.Name));
            Assert.Equal("notice-push", envelope.RootElement.GetProperty("type").GetString());
            using var content = JsonDocument.Parse(envelope.RootElement.GetProperty("content").GetString()!);
            Assert.Equal(["createTime", "updateTime", "creator", "updater", "deleted", "id", "title", "type", "content", "status"],
                content.RootElement.EnumerateObject().Select(property => property.Name));
            Assert.Equal(id, content.RootElement.GetProperty("id").GetInt64());
            Assert.Equal(title, content.RootElement.GetProperty("title").GetString());
            Assert.False(content.RootElement.GetProperty("deleted").GetBoolean());
            Assert.Equal(got.GetProperty("createTime").GetInt64(), content.RootElement.GetProperty("createTime").GetInt64());
        }

        // SSE 默认关闭：不发送，仍返回 true；之后 WebSocket 上第一条是 ping 的回包
        Assert.True(Http.AssertSuccess(await CallAsync(HttpMethod.Post, $"/push?id={id}&transport=SSE", token)).GetBoolean());
        await SendAsync(socket, "ping");
        Assert.Equal("pong", await ReceiveAsync(socket));

        Http.AssertError(await CallAsync(HttpMethod.Post, $"/push?id={id}&transport=sse", token), 400, "推送方式必须是 WEBSOCKET 或 SSE");
        // 先查公告：不存在时按系统异常，即使推送方式不合法
        Http.AssertError(await CallAsync(HttpMethod.Post, $"/push?id={id + 1_000_000}&transport=sse", token), 500, "系统异常");
        Http.AssertError(await CallAsync(HttpMethod.Post, "/push", token), 400, "请求参数缺失:id");

        await socket.CloseAsync(WebSocketCloseStatus.NormalClosure, "", Http.Ct);
        Http.AssertSuccess(await CallAsync(HttpMethod.Delete, $"/delete?id={id}", token));
    }
}
