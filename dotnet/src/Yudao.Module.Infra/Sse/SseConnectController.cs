using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common;
using Yudao.Framework.Push;
using Yudao.Framework.Push.Sse;
using Yudao.Framework.Security;
using Yudao.Framework.Web;

namespace Yudao.Module.Infra.Sse;

[ApiController]
[Route("infra/sse")]
[SseEnabledOnly]
[NonApiEndpoint(true)]
public sealed class SseConnectController(SseEndpointHandler handler) : ControllerBase
{
    [HttpGet("connect")]
    public async Task<EmptyResult> ConnectAsync([RequestParam("clientId", Required = false)] string? clientId)
    {
        await handler.ConnectAsync(HttpContext, clientId);
        return new EmptyResult();
    }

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
