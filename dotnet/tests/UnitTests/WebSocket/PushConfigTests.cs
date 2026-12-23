using System.Reflection;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ApplicationModels;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Options;
using NewLife.RocketMQ.Protocol;
using Xunit;
using Yudao.Framework.Mq;
using Yudao.Framework.Sse;
using Yudao.Framework.WebSocket;
using Yudao.Module.Infra.Sse;
using Yudao.Module.Infra.WebSocket;

namespace Yudao.UnitTests.WebSocket;

public sealed class PushConfigTests
{
    /// <summary>YUDAO_WEBSOCKET_ENABLE：get-config 返回实际开关，关闭时移除 /infra/ws。</summary>
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void WebSocketSwitch(bool enable)
    {
        using var provider = new ServiceCollection().AddOptions().AddYudaoWebSocket(enable: enable).BuildServiceProvider();
        var controller = new SseController(new SseOptions(), provider.GetRequiredService<WebSocketProperties>(), Options.Create(new JsonOptions()), provider);

        var config = controller.GetSseConfig().Data!;
        Assert.Equal(enable, config.WebsocketEnabled);
        Assert.False(config.SseEnabled);

        var type = typeof(WebSocketController);
        var application = new ApplicationModel();
        application.Controllers.Add(new ControllerModel(type.GetTypeInfo(), type.GetCustomAttributes(inherit: true)));
        foreach (var convention in provider.GetRequiredService<IOptions<MvcOptions>>().Value.Conventions)
        {
            convention.Apply(application);
        }
        Assert.Equal(enable ? 1 : 0, application.Controllers.Count);
    }

    [Theory]
    [InlineData(SendStatus.SendOK, true)]
    [InlineData(SendStatus.FlushDiskTimeout, true)]
    [InlineData(SendStatus.FlushSlaveTimeout, true)]
    [InlineData(SendStatus.SlaveNotAvailable, true)]
    [InlineData(SendStatus.SendError, false)]
    public void RocketMqStoredStatus(SendStatus status, bool stored) => Assert.Equal(stored, RocketMqBroadcast.IsStored(status));
}
