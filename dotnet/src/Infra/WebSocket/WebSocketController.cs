using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Security;
using Yudao.Framework.WebSocket;

namespace Yudao.Module.Infra.WebSocket;

[WebSocketEnabledOnly]
[NonApiEndpoint(false)]
public sealed class WebSocketController(WebSocketHandler handler) : ControllerBase
{
    /// <summary>
    /// 任何方法都进入握手处理（Spring 的 WebSocketHttpRequestHandler 不限方法，非 GET 返回 405）；路径在 Java 的安全配置里放行，
    /// 未登录时握手拦截器返回 200 空响应。
    /// </summary>
    [Route("infra/ws")]
    [PathPermitAll]
    public async Task<EmptyResult> HandshakeAsync()
    {
        await handler.HandleAsync(HttpContext);
        return new EmptyResult();
    }
}
