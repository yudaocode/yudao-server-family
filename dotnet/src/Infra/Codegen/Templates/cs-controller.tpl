using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
<%if Cs.AdminScene%>
using Yudao.Framework.Security;
<%end%>
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace <%Cs.Namespace%>;

[ApiController]
[Route(<%Cs.RouteLiteral%>)]
public sealed class <%Cs.Class%>Controller(I<%Cs.Class%>Service <%Cs.ServiceVar%>) : ControllerBase
{
    [HttpPost("create")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionCreate%>)]
<%end%>
    public async Task<CommonResult<long>> Create<%Cs.Class%>Async([FromBody] <%Cs.Class%>SaveReqVO createReqVO)
    {
        var id = await <%Cs.ServiceVar%>.Create<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionUpdate%>)]
<%end%>
    public async Task<CommonResult<bool>> Update<%Cs.Class%>Async([FromBody] <%Cs.Class%>SaveReqVO updateReqVO)
    {
        await <%Cs.ServiceVar%>.Update<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%Cs.Class%>Async([RequestParam("id")] long id)
    {
        await <%Cs.ServiceVar%>.Delete<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%Cs.Class%>ListAsync([RequestParam("ids")] LongList ids)
    {
        await <%Cs.ServiceVar%>.Delete<%Cs.Class%>ListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<<%Cs.Class%>RespVO?>> Get<%Cs.Class%>Async([RequestParam("id")] long id) =>
        CommonResult.Success<<%Cs.Class%>RespVO?>(await <%Cs.ServiceVar%>.Get<%Cs.Class%>Async(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<PageResult<<%Cs.Class%>RespVO>>> Get<%Cs.Class%>PageAsync([FromQueryObject] <%Cs.Class%>PageReqVO pageReqVO) =>
        CommonResult.Success(await <%Cs.ServiceVar%>.Get<%Cs.Class%>PageAsync(HttpContext.GetTenantScope(), pageReqVO));
}
