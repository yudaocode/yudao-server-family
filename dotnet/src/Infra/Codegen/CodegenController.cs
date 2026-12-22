using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.File;

namespace Yudao.Module.Infra.Codegen;

[ApiController]
[Tags("管理后台 - 代码生成器")]
[Route("admin-api/infra/codegen")]
public sealed class CodegenController(ICodegenService codegenService, ILogger<CodegenController> logger) : ControllerBase
{
    [EndpointSummary("获得数据库自带的表定义列表")]
    [HttpGet("db/table/list")]
    [PreAuthorize("infra:codegen:query")]
    public async Task<CommonResult<List<DatabaseTableRespVO>>> GetDatabaseTableListAsync(
        [RequestParam("dataSourceConfigId")] long dataSourceConfigId,
        [RequestParam("name", Required = false)] string? name,
        [RequestParam("comment", Required = false)] string? comment) =>
        CommonResult.Success(await codegenService.GetDatabaseTableListAsync(dataSourceConfigId, name, comment));

    [EndpointSummary("获得表定义列表")]
    [HttpGet("table/list")]
    [PreAuthorize("infra:codegen:query")]
    public async Task<CommonResult<List<CodegenTableRespVO>>> GetCodegenTableListAsync([RequestParam("dataSourceConfigId")] long dataSourceConfigId) =>
        CommonResult.Success(await codegenService.GetCodegenTableListAsync(dataSourceConfigId));

    [EndpointSummary("获得表定义分页")]
    [HttpGet("table/page")]
    [PreAuthorize("infra:codegen:query")]
    public async Task<CommonResult<PageResult<CodegenTableRespVO>>> GetCodegenTablePageAsync([FromQueryObject] CodegenTablePageReqVO pageReqVO) =>
        CommonResult.Success(await codegenService.GetCodegenTablePageAsync(pageReqVO));

    [EndpointSummary("获得表和字段的明细")]
    [HttpGet("detail")]
    [PreAuthorize("infra:codegen:query")]
    public async Task<CommonResult<CodegenDetailRespVO>> GetCodegenDetailAsync([RequestParam("tableId")] long tableId) =>
        CommonResult.Success(await codegenService.GetCodegenDetailAsync(tableId));

    /// <summary>作者取登录用户的昵称（LoginUser.info 里的 nickname），没有时为 null。</summary>
    [EndpointSummary("基于数据库的表结构，创建代码生成器的表和字段定义")]
    [HttpPost("create-list")]
    [PreAuthorize("infra:codegen:create")]
    public async Task<CommonResult<List<long>>> CreateCodegenListAsync([FromBody] CodegenCreateListReqVO reqVO)
    {
        var loginUser = HttpContext.GetLoginUser();
        var author = loginUser is not null && loginUser.Info.TryGetValue("nickname", out var nickname) ? nickname : null;
        return CommonResult.Success(await codegenService.CreateCodegenListAsync(loginUser?.Id, author, reqVO));
    }

    [EndpointSummary("更新数据库的表和字段定义")]
    [HttpPut("update")]
    [PreAuthorize("infra:codegen:update")]
    public async Task<CommonResult<bool>> UpdateCodegenAsync([FromBody] CodegenUpdateReqVO updateReqVO)
    {
        await codegenService.UpdateCodegenAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("基于数据库的表结构，同步数据库的表和字段定义")]
    [HttpPut("sync-from-db")]
    [PreAuthorize("infra:codegen:update")]
    public async Task<CommonResult<bool>> SyncCodegenFromDBAsync([RequestParam("tableId")] long tableId)
    {
        await codegenService.SyncCodegenFromDBAsync(HttpContext.GetLoginUserId(), tableId);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除数据库的表和字段定义")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:codegen:delete")]
    public async Task<CommonResult<bool>> DeleteCodegenAsync([RequestParam("tableId")] long tableId)
    {
        await codegenService.DeleteCodegenAsync(HttpContext.GetLoginUserId(), tableId);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除数据库的表和字段定义")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:codegen:delete")]
    public async Task<CommonResult<bool>> DeleteCodegenListAsync([RequestParam("tableIds")] LongList tableIds)
    {
        await codegenService.DeleteCodegenListAsync(HttpContext.GetLoginUserId(), tableIds);
        return CommonResult.Success(true);
    }

    [EndpointSummary("预览生成代码")]
    [HttpGet("preview")]
    [PreAuthorize("infra:codegen:preview")]
    public async Task<CommonResult<List<CodegenPreviewRespVO>>> PreviewCodegenAsync([RequestParam("tableId")] long tableId) =>
        CommonResult.Success(await codegenService.PreviewCodegenAsync(tableId));

    [EndpointSummary("下载生成代码")]
    [HttpGet("download")]
    [PreAuthorize("infra:codegen:download")]
    public async Task DownloadCodegenAsync([RequestParam("tableId")] long tableId)
    {
        var bytes = await codegenService.DownloadCodegenAsync(tableId);
        using var content = new MemoryStream(bytes, writable: false);
        await FileAttachments.WriteAsync(Response, "codegen.zip", content, logger, HttpContext.RequestAborted);
    }
}
