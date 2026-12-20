using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itdate;

[ApiController]
[Route("admin-api/infra/it-date")]
public sealed class ItDateController(IItDateService itDateService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("infra:it-date:create")]
    public async Task<CommonResult<long>> CreateItDateAsync([FromBody] ItDateSaveReqVO createReqVO)
    {
        var id = await itDateService.CreateItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
    [PreAuthorize("infra:it-date:update")]
    public async Task<CommonResult<bool>> UpdateItDateAsync([FromBody] ItDateSaveReqVO updateReqVO)
    {
        await itDateService.UpdateItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("infra:it-date:delete")]
    public async Task<CommonResult<bool>> DeleteItDateAsync([RequestParam("id")] long id)
    {
        await itDateService.DeleteItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("infra:it-date:delete")]
    public async Task<CommonResult<bool>> DeleteItDateListAsync([RequestParam("ids")] LongList ids)
    {
        await itDateService.DeleteItDateListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("infra:it-date:query")]
    public async Task<CommonResult<ItDateRespVO?>> GetItDateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ItDateRespVO?>(await itDateService.GetItDateAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("infra:it-date:query")]
    public async Task<CommonResult<PageResult<ItDateRespVO>>> GetItDatePageAsync([FromQueryObject] ItDatePageReqVO pageReqVO) =>
        CommonResult.Success(await itDateService.GetItDatePageAsync(HttpContext.GetTenantScope(), pageReqVO));
}
