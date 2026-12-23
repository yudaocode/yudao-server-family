using System.Text.Json;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Sse;
using Yudao.Framework.Web;
using Yudao.Framework.WebSocket;

namespace Yudao.Module.Infra.Sse;

[ApiController]
[Tags("管理后台 - SSE")]
[Route("admin-api/infra/sse")]
public sealed class SseController(
    SseOptions options, WebSocketProperties webSocket, IOptions<JsonOptions> jsonOptions, IServiceProvider provider) : ControllerBase
{
    /// <summary>演示消息的类型（SseController.DEMO_MESSAGE_TYPE）。</summary>
    private const string DemoMessageType = "demo-sse-test";

    private readonly SseMessageSender? _sender = provider.GetService<SseMessageSender>();

    /// <summary>只要求登录。SSE 关闭时没有 SseProperties，路径与间隔为 null。</summary>
    [EndpointSummary("获得 SSE 配置")]
    [HttpGet("get-config")]
    public CommonResult<SseConfigRespVO> GetSseConfig() => CommonResult.Success(new SseConfigRespVO
    {
        SseEnabled = _sender is not null,
        SsePath = _sender is null ? null : SseOptions.Path,
        SseHeartbeatInterval = _sender is null ? null : (long)options.HeartbeatInterval.TotalMilliseconds,
        SseRetryInterval = _sender is null ? null : (long)options.RetryInterval.TotalMilliseconds,
        WebsocketEnabled = webSocket.Enable,
    });

    /// <summary>先校验请求体，再判权限码，SSE 关闭时 501；没有 toUserId 时发给当前租户的全部管理员。返回事件编号。</summary>
    [EndpointSummary("发送 SSE 演示消息")]
    [HttpPost("send-demo")]
    [PreAuthorize("infra:sse:send")]
    public async Task<CommonResult<string>> SendDemoMessageAsync([FromBody] SseDemoSendReqVO reqVO)
    {
        if (_sender is null)
        {
            throw new ServiceException(GlobalErrorCodes.NotImplemented.Code, "SSE 未开启，请配置 yudao.sse.enable=true");
        }
        var content = new SseDemoReceiveMessage
        {
            FromUserId = HttpContext.GetLoginUserId(),
            Text = reqVO.Text,
            Single = reqVO.ToUserId is not null,
        };
        var eventId = await _sender.SendAsync(HttpContext.GetTenantScope().IdOrNull, null, UserType.Admin, reqVO.ToUserId,
            DemoMessageType, JsonSerializer.Serialize(content, jsonOptions.Value.JsonSerializerOptions));
        return CommonResult.Success(eventId);
    }
}
