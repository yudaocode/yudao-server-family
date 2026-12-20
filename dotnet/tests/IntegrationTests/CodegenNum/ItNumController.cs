using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itnum;

[ApiController]
[Route("admin-api/infra/it-num")]
public sealed class ItNumController(IItNumService itNumService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("infra:it-num:create")]
    public async Task<CommonResult<long>> CreateItNumAsync([FromBody] ItNumSaveReqVO createReqVO)
    {
        var id = await itNumService.CreateItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
    [PreAuthorize("infra:it-num:update")]
    public async Task<CommonResult<bool>> UpdateItNumAsync([FromBody] ItNumSaveReqVO updateReqVO)
    {
        await itNumService.UpdateItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("infra:it-num:delete")]
    public async Task<CommonResult<bool>> DeleteItNumAsync([RequestParam("id")] long id)
    {
        await itNumService.DeleteItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("infra:it-num:delete")]
    public async Task<CommonResult<bool>> DeleteItNumListAsync([RequestParam("ids")] LongList ids)
    {
        await itNumService.DeleteItNumListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("infra:it-num:query")]
    public async Task<CommonResult<ItNumRespVO?>> GetItNumAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ItNumRespVO?>(await itNumService.GetItNumAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("infra:it-num:query")]
    public async Task<CommonResult<PageResult<ItNumRespVO>>> GetItNumPageAsync([FromQueryObject] ItNumPageReqVO pageReqVO) =>
        CommonResult.Success(await itNumService.GetItNumPageAsync(HttpContext.GetTenantScope(), pageReqVO));
}
