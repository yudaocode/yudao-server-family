<%if Cs.HasExcelJson%>
using System.Text.Encodings.Web;
using System.Text.Json;
<%end%>
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
<%if Cs.AdminScene%>
using Yudao.Framework.Security;
<%end%>
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace <%Cs.Namespace%>;

[ApiController]
[Tags(<%Cs.Docs.Tag%>)]
[Route(<%Cs.RouteLiteral%>)]
public sealed class <%Cs.Class%>Controller(I<%Cs.Class%>Service <%Cs.ServiceVar%>, ExcelExporter excel) : ControllerBase
{
<%if Cs.HasExcelJson%>
    private static readonly JsonSerializerOptions JsonOptions = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

<%end%>
    private static readonly IReadOnlyList<ExcelColumn<<%Cs.Class%>RespVO>> ExcelColumns =
    [
<%for c in Cs.RespColumns%>
        ExcelColumn.<%c.ExcelFactory%><<%Cs.Class%>RespVO<%c.ExcelElement%>>(<%c.ExcelArguments%>),
<%end%>
    ];

    [EndpointSummary(<%Cs.Docs.Create%>)]
    [HttpPost("create")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionCreate%>)]
<%end%>
    public async Task<CommonResult<long>> Create<%Cs.Class%>Async([FromBody] <%Cs.Class%>SaveReqVO createReqVO)
    {
        var id = await <%Cs.ServiceVar%>.Create<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [EndpointSummary(<%Cs.Docs.Update%>)]
    [HttpPut("update")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionUpdate%>)]
<%end%>
    public async Task<CommonResult<bool>> Update<%Cs.Class%>Async([FromBody] <%Cs.Class%>SaveReqVO updateReqVO)
    {
        await <%Cs.ServiceVar%>.Update<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary(<%Cs.Docs.Delete%>)]
    [HttpDelete("delete")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%Cs.Class%>Async([RequestParam("id")] long id)
    {
        await <%Cs.ServiceVar%>.Delete<%Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

<%if !IsTree%>
    [EndpointSummary(<%Cs.Docs.DeleteList%>)]
    [HttpDelete("delete-list")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%Cs.Class%>ListAsync([RequestParam("ids")] LongList ids)
    {
        await <%Cs.ServiceVar%>.Delete<%Cs.Class%>ListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

<%end%>
    [EndpointSummary(<%Cs.Docs.Get%>)]
    [HttpGet("get")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<<%Cs.Class%>RespVO?>> Get<%Cs.Class%>Async([RequestParam("id")] long id) =>
        CommonResult.Success<<%Cs.Class%>RespVO?>(await <%Cs.ServiceVar%>.Get<%Cs.Class%>Async(HttpContext.GetTenantScope(), id));

<%if IsTree%>
    [EndpointSummary(<%Cs.Docs.List%>)]
    [HttpGet("list")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<IReadOnlyList<<%Cs.Class%>RespVO>>> Get<%Cs.Class%>ListAsync([FromQueryObject] <%Cs.Class%>ListReqVO request) =>
        CommonResult.Success(await <%Cs.ServiceVar%>.Get<%Cs.Class%>ListAsync(HttpContext.GetTenantScope(), request));
<%else%>
    [EndpointSummary(<%Cs.Docs.Page%>)]
    [HttpGet("page")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<PageResult<<%Cs.Class%>RespVO>>> Get<%Cs.Class%>PageAsync([FromQueryObject] <%Cs.Class%>PageReqVO pageReqVO) =>
        CommonResult.Success(await <%Cs.ServiceVar%>.Get<%Cs.Class%>PageAsync(HttpContext.GetTenantScope(), pageReqVO));
<%end%>

    [EndpointSummary(<%Cs.Docs.Export%>)]
    [HttpGet("export-excel")]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionExport%>)]
<%end%>
    [ApiAccessLog(OperateType = OperateType.Export)]
    public async Task<IActionResult> Export<%Cs.Class%>ExcelAsync([FromQueryObject] <%Cs.Class%><%if IsTree%>List<%else%>Page<%end%>ReqVO request)
    {
<%if IsTree%>
        var rows = await <%Cs.ServiceVar%>.Get<%Cs.Class%>ListAsync(HttpContext.GetTenantScope(), request);
<%else%>
        request.PageSize = PageParam.PageSizeNone;
        var rows = (await <%Cs.ServiceVar%>.Get<%Cs.Class%>PageAsync(HttpContext.GetTenantScope(), request)).List;
<%end%>
        return excel.Download(<%Cs.ExcelFile%>, "数据", ExcelColumns, rows);
    }
<%for s in Cs.Subs%>

<%if Cs.HasErpSubs%>
    [EndpointSummary(<%s.Cs.Docs.Page%>)]
    [HttpGet(<%s.RoutePage%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<PageResult<<%s.Cs.Class%>RespVO>>> Get<%s.Cs.Class%>PageAsync(
        [FromQueryObject(Validate = false)] PageParam page, [RequestParam(<%s.JoinJsonLiteral%>)] <%s.JoinParamType%> parentId) =>
        CommonResult.Success(await <%Cs.ServiceVar%>.Get<%s.Cs.Class%>PageAsync(HttpContext.GetTenantScope(), page, parentId));

    [EndpointSummary(<%s.Cs.Docs.Create%>)]
    [HttpPost(<%s.RouteCreate%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionCreate%>)]
<%end%>
    public async Task<CommonResult<long>> Create<%s.Cs.Class%>Async([FromBody] <%s.Cs.Class%>SaveReqVO request) =>
        CommonResult.Success(await <%Cs.ServiceVar%>.Create<%s.Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), request));

    [EndpointSummary(<%s.Cs.Docs.Update%>)]
    [HttpPut(<%s.RouteUpdate%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionUpdate%>)]
<%end%>
    public async Task<CommonResult<bool>> Update<%s.Cs.Class%>Async([FromBody] <%s.Cs.Class%>SaveReqVO request)
    {
        await <%Cs.ServiceVar%>.Update<%s.Cs.Class%>Async(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), request);
        return CommonResult.Success(true);
    }

    [EndpointSummary(<%s.Cs.Docs.Delete%>)]
    [HttpDelete(<%s.RouteDelete%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%s.Cs.Class%>Async([RequestParam("id")] long id)
    {
        await <%Cs.ServiceVar%>.Delete<%s.Cs.Class%>ListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), [id]);
        return CommonResult.Success(true);
    }

    [EndpointSummary(<%s.Cs.Docs.DeleteList%>)]
    [HttpDelete(<%s.RouteDeleteList%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionDelete%>)]
<%end%>
    public async Task<CommonResult<bool>> Delete<%s.Cs.Class%>ListAsync([RequestParam("ids")] LongList ids)
    {
        await <%Cs.ServiceVar%>.Delete<%s.Cs.Class%>ListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids.Values);
        return CommonResult.Success(true);
    }

    [EndpointSummary(<%s.Cs.Docs.Get%>)]
    [HttpGet(<%s.RouteGet%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<<%s.Cs.Class%>RespVO?>> Get<%s.Cs.Class%>Async([RequestParam("id")] long id) =>
        CommonResult.Success<<%s.Cs.Class%>RespVO?>(await <%Cs.ServiceVar%>.Get<%s.Cs.Class%>Async(HttpContext.GetTenantScope(), id));
<%else%>
    [EndpointSummary(<%if s.Many%><%s.Cs.Docs.List%><%else%><%s.Cs.Docs.Get%><%end%>)]
    [HttpGet(<%s.RouteLookup%>)]
<%if Cs.AdminScene%>
    [PreAuthorize(<%Cs.PermissionQuery%>)]
<%end%>
    public async Task<CommonResult<<%s.LookupType%>>> Get<%s.LookupName%>Async([RequestParam(<%s.JoinJsonLiteral%>)] <%s.JoinParamType%> parentId) =>
        CommonResult.Success<<%s.LookupType%>>(await <%Cs.ServiceVar%>.Get<%s.LookupName%>Async(HttpContext.GetTenantScope(), parentId));
<%end%>
<%end%>
}
