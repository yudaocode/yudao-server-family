using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Sse;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Sse;

[ApiController]
[Tags("SSE 连接")]
[Route("infra/sse")]
[SseEnabledOnly]
[NonApiEndpoint(true)]
public sealed class SseConnectController(SseEndpointHandler handler) : ControllerBase
{
    [EndpointSummary("建立 SSE 连接")]
    [HttpGet("connect")]
    public async Task<EmptyResult> ConnectAsync([RequestParam("clientId", Required = false)] string? clientId)
    {
        await handler.ConnectAsync(HttpContext, clientId);
        return new EmptyResult();
    }

    [EndpointSummary("关闭 SSE 连接")]
    [HttpPost("close")]
    public async Task<CommonResult<bool>> CloseAsync([RequestParam("connectionId")] string connectionId)
    {
        if (HttpContext.GetLoginUser() is not { } user)
        {
            throw ServiceException.Of(GlobalErrorCodes.Unauthorized);
        }
        return await handler.CloseAsync(user, connectionId);
    }
}
