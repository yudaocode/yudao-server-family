using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.File;

[ApiController]
[Route("admin-api/infra/file-config")]
public sealed class FileConfigController(IFileConfigService fileConfigService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("infra:file-config:create")]
    public async Task<CommonResult<long>> CreateFileConfigAsync([FromBody] FileConfigSaveReqVO createReqVO) =>
        CommonResult.Success(await fileConfigService.CreateFileConfigAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("infra:file-config:update")]
    public async Task<CommonResult<bool>> UpdateFileConfigAsync([FromBody] FileConfigSaveReqVO updateReqVO)
    {
        await fileConfigService.UpdateFileConfigAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpPut("update-master")]
    [PreAuthorize("infra:file-config:update")]
    public async Task<CommonResult<bool>> UpdateFileConfigMasterAsync([RequestParam("id")] long id)
    {
        await fileConfigService.UpdateFileConfigMasterAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("infra:file-config:delete")]
    public async Task<CommonResult<bool>> DeleteFileConfigAsync([RequestParam("id")] long id)
    {
        await fileConfigService.DeleteFileConfigAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("infra:file-config:delete")]
    public async Task<CommonResult<bool>> DeleteFileConfigListAsync([RequestParam("ids")] LongList ids)
    {
        await fileConfigService.DeleteFileConfigListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<FileConfigRespVO?>> GetFileConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success<FileConfigRespVO?>(await fileConfigService.GetFileConfigAsync(id));

    [HttpGet("page")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<PageResult<FileConfigRespVO>>> GetFileConfigPageAsync([FromQueryObject] FileConfigPageReqVO pageVO) =>
        CommonResult.Success(await fileConfigService.GetFileConfigPageAsync(pageVO));

    /// <summary>测试上传是写入链，不接收请求取消信号（dotnet/AGENTS.md 第 13 节）。</summary>
    [HttpGet("test")]
    [PreAuthorize("infra:file-config:query")]
    public async Task<CommonResult<string>> TestFileConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success(await fileConfigService.TestFileConfigAsync(HttpContext.GetLoginUserId(), id, CancellationToken.None));
}
