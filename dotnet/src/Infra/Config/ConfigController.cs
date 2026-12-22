using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Config;

[ApiController]
[Tags("管理后台 - 参数配置")]
[Route("admin-api/infra/config")]
public sealed class ConfigController(IConfigService configService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("创建参数配置")]
    [HttpPost("create")]
    [PreAuthorize("infra:config:create")]
    public async Task<CommonResult<long>> CreateConfigAsync([FromBody] ConfigSaveReqVO createReqVO) =>
        CommonResult.Success(await configService.CreateConfigAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("修改参数配置")]
    [HttpPut("update")]
    [PreAuthorize("infra:config:update")]
    public async Task<CommonResult<bool>> UpdateConfigAsync([FromBody] ConfigSaveReqVO updateReqVO)
    {
        await configService.UpdateConfigAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除参数配置")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:config:delete")]
    public async Task<CommonResult<bool>> DeleteConfigAsync([RequestParam("id")] long id)
    {
        await configService.DeleteConfigAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除参数配置")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:config:delete")]
    public async Task<CommonResult<bool>> DeleteConfigListAsync([RequestParam("ids")] LongList ids)
    {
        await configService.DeleteConfigListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得参数配置")]
    [HttpGet("get")]
    [PreAuthorize("infra:config:query")]
    public async Task<CommonResult<ConfigRespVO?>> GetConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ConfigRespVO?>(await configService.GetConfigAsync(id));

    /// <summary>不可见的配置不返回给前端；只要求登录。</summary>
    [EndpointSummary("根据参数键名查询参数值")]
    [HttpGet("get-value-by-key")]
    public async Task<CommonResult<string?>> GetConfigKeyAsync([RequestParam("key")] string key) =>
        CommonResult.Success<string?>(await configService.GetConfigValueByKeyAsync(key));

    [EndpointSummary("获取参数配置分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:config:query")]
    public async Task<CommonResult<PageResult<ConfigRespVO>>> GetConfigPageAsync([FromQueryObject] ConfigPageReqVO pageReqVO) =>
        CommonResult.Success(await configService.GetConfigPageAsync(pageReqVO));

    /// <summary>ConfigController#exportConfig 的 ConfigPageReqVO 没有 @Valid：分页参数不校验。</summary>
    [EndpointSummary("导出参数配置")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:config:export")]
    public async Task<IActionResult> ExportConfigExcelAsync([FromQueryObject(Validate = false)] ConfigPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await configService.GetConfigPageAsync(exportReqVO)).List;
        return excel.Download(ConfigExcel.FileName, ConfigExcel.SheetName, ConfigExcel.Columns, list);
    }
}
