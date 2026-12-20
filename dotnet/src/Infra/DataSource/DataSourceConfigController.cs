using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.DataSource;

[ApiController]
[Route("admin-api/infra/data-source-config")]
public sealed class DataSourceConfigController(IDataSourceConfigService dataSourceConfigService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("infra:data-source-config:create")]
    public async Task<CommonResult<long>> CreateDataSourceConfigAsync([FromBody] DataSourceConfigSaveReqVO createReqVO) =>
        CommonResult.Success(await dataSourceConfigService.CreateDataSourceConfigAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("infra:data-source-config:update")]
    public async Task<CommonResult<bool>> UpdateDataSourceConfigAsync([FromBody] DataSourceConfigSaveReqVO updateReqVO)
    {
        await dataSourceConfigService.UpdateDataSourceConfigAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("infra:data-source-config:delete")]
    public async Task<CommonResult<bool>> DeleteDataSourceConfigAsync([RequestParam("id")] long id)
    {
        await dataSourceConfigService.DeleteDataSourceConfigAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("infra:data-source-config:delete")]
    public async Task<CommonResult<bool>> DeleteDataSourceConfigListAsync([RequestParam("ids")] LongList ids)
    {
        await dataSourceConfigService.DeleteDataSourceConfigListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("infra:data-source-config:query")]
    public async Task<CommonResult<DataSourceConfigRespVO?>> GetDataSourceConfigAsync([RequestParam("id")] long id) =>
        CommonResult.Success<DataSourceConfigRespVO?>(await dataSourceConfigService.GetDataSourceConfigAsync(id));

    [HttpGet("list")]
    [PreAuthorize("infra:data-source-config:query")]
    public async Task<CommonResult<List<DataSourceConfigRespVO>>> GetDataSourceConfigListAsync() =>
        CommonResult.Success(await dataSourceConfigService.GetDataSourceConfigListAsync());
}
