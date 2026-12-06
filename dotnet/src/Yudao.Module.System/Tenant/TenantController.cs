using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Validation;
using Yudao.Framework.Web;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Tenant;

[ApiController]
[Route("admin-api/system/tenant")]
public sealed class TenantController(ITenantService tenantService) : ControllerBase
{
    private static readonly PatternAttribute WebsitePattern = new(@"^[a-zA-Z0-9.-]+(:\d{1,5})?$", "网站域名格式不正确");

    /// <summary>
    /// 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName，@PermitAll + @TenantIgnore。
    /// </summary>
    [HttpGet("get-id-by-name")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<long?>> GetTenantIdByNameAsync([RequestParam("name")] string name)
    {
        var tenant = await tenantService.GetTenantByNameAsync(name, HttpContext.RequestAborted);
        return CommonResult.Success(tenant?.Id);
    }

    /// <summary>
    /// 获取开启状态的租户精简列表。Java：TenantController#getTenantSimpleList，@PermitAll + @TenantIgnore。
    /// </summary>
    [HttpGet("simple-list")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<IReadOnlyList<TenantRespVO>>> GetTenantSimpleListAsync()
    {
        var list = await tenantService.GetTenantListByStatusAsync(SystemEnums.StatusEnable, HttpContext.RequestAborted);
        return CommonResult.Success(list);
    }

    /// <summary>
    /// 使用域名获得租户；不存在或已禁用时 data 为 null。Java：TenantController#getTenantByWebsite，@PermitAll + @TenantIgnore。
    /// </summary>
    [HttpGet("get-by-website")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<TenantRespVO?>> GetTenantByWebsiteAsync([RequestParam("website")] string website)
    {
        if (!WebsitePattern.IsValid(website))
        {
            // 构造参数里的文案存在 ErrorMessageString 里，ErrorMessage 属性为 null
            throw ServiceException.InvalidParam(WebsitePattern.FormatErrorMessage("website"));
        }
        var tenant = await tenantService.GetEnabledTenantByWebsiteAsync(website, HttpContext.RequestAborted);
        return CommonResult.Success<TenantRespVO?>(tenant);
    }
}
