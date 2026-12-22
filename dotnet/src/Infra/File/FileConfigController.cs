using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.File;

[ApiController]
[Tags("管理后台 - 文件配置")]
[Route("admin-api/infra/file-config")]
public sealed class FileConfigController(IFileConfigService fileConfigService) : ControllerBase
{
    [EndpointSummary("创建文件配置")]
    [HttpPost("create")]
    [PreAuthorize("infra:file-config:create")]
    public async Task<CommonResult<long>> CreateFileConfigAsync([FromBody] FileConfigSaveReqVO createReqVO) =>
        CommonResult.Success(await fileConfigService.CreateFileConfigAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("更新文件配置")]
    [HttpPut("update")]
    [PreAuthorize("infra:file-config:update")]
    public async Task<CommonResult<bool>> UpdateFileConfigAsync([FromBody] FileConfigSaveReqVO updateReqVO)
    {
        await fileConfigService.UpdateFileConfigAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("更新文件配置为 Master")]
    [HttpPut("update-master")]
    [PreAuthorize("infra:file-config:update")]
    public async Task<CommonResult<bool>> UpdateFileConfigMasterAsync([RequestParam("id")] long id)
    {
        await fileConfigService.UpdateFileConfigMasterAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除文件配置")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:file-config:delete")]
    public async Task<CommonResult<bool>> DeleteFileConfigAsync([RequestParam("id")] long id)
    {
        await fileConfigService.DeleteFileConfigAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除文件配置")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:file-config:delete")]
    public async Task<CommonResult<bool>> DeleteFileConfigListAsync([RequestParam("ids")] LongList ids)
    {
        await fileConfigService.DeleteFileConfigListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得文件配置")]
    [HttpGet("get")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<FileConfigRespVO?>> GetFileConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success<FileConfigRespVO?>(await fileConfigService.GetFileConfigAsync(id));

    [EndpointSummary("获得文件配置分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<PageResult<FileConfigRespVO>>> GetFileConfigPageAsync([FromQueryObject] FileConfigPageReqVO pageVO) =>
        CommonResult.Success(await fileConfigService.GetFileConfigPageAsync(pageVO));

    /// <summary>测试上传是写入链，不接收请求取消信号（dotnet/AGENTS.md 第 13 节）。</summary>
    [EndpointSummary("测试文件配置是否正确")]
    [HttpGet("test")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<string>> TestFileConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success(await fileConfigService.TestFileConfigAsync(HttpContext.GetLoginUserId(), id, CancellationToken.None));
}
