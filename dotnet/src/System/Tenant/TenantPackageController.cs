using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Tenant;

[ApiController]
[Tags("管理后台 - 租户套餐")]
[Route("admin-api/system/tenant-package")]
public sealed class TenantPackageController(ITenantPackageService packageService) : ControllerBase
{
    [EndpointSummary("创建租户套餐")]
    [HttpPost("create")]
    [PreAuthorize("system:tenant-package:create")]
    public async Task<CommonResult<long>> CreateTenantPackageAsync([FromBody] TenantPackageSaveReqVO createReqVO) =>
        CommonResult.Success(await packageService.CreateTenantPackageAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("更新租户套餐")]
    [HttpPut("update")]
    [PreAuthorize("system:tenant-package:update")]
    public async Task<CommonResult<bool>> UpdateTenantPackageAsync([FromBody] TenantPackageSaveReqVO updateReqVO)
    {
        await packageService.UpdateTenantPackageAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除租户套餐")]
    [HttpDelete("delete")]
    [PreAuthorize("system:tenant-package:delete")]
    public async Task<CommonResult<bool>> DeleteTenantPackageAsync([RequestParam("id")] long id)
    {
        await packageService.DeleteTenantPackageAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除租户套餐")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:tenant-package:delete")]
    public async Task<CommonResult<bool>> DeleteTenantPackageListAsync([RequestParam("ids")] LongList ids)
    {
        await packageService.DeleteTenantPackageListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得租户套餐")]
    [HttpGet("get")]
    [PreAuthorize("system:tenant-package:query")]
    public async Task<CommonResult<TenantPackageRespVO?>> GetTenantPackageAsync([RequestParam("id")] long id) =>
        CommonResult.Success<TenantPackageRespVO?>(await packageService.GetTenantPackageAsync(id));

    [EndpointSummary("获得租户套餐分页")]
    [HttpGet("page")]
    [PreAuthorize("system:tenant-package:query")]
    public async Task<CommonResult<PageResult<TenantPackageRespVO>>> GetTenantPackagePageAsync([FromQueryObject] TenantPackagePageReqVO pageVO) =>
        CommonResult.Success(await packageService.GetTenantPackagePageAsync(pageVO));

    /// <summary>只包含开启的套餐；只要求登录。</summary>
    [EndpointSummary("获取租户套餐精简信息列表")]
    [HttpGet("get-simple-list")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<TenantPackageSimpleRespVO>>> GetTenantPackageListAsync() =>
        CommonResult.Success(await packageService.GetTenantPackageSimpleListAsync());
}
