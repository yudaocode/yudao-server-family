using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Tenant;

[ApiController]
[Tags("管理后台 - 租户")]
[Route("admin-api/system/tenant")]
public sealed class TenantController(ITenantService tenantService, ITenantManageService manageService, ExcelExporter excel) : ControllerBase
{
    // Java TenantController:70 的 "^[a-zA-Z0-9.-]+(:\\d{1,5})?$"：Java 的 \d 默认只匹配 ASCII 数字，.NET 的 \d 含全角等 Unicode 数字，
    // 所以端口写成 [0-9]（e2e test_tenant.PreLoginTenantTest.test_simple_list_and_website 期望全角端口报 400）。
    internal static readonly PatternAttribute WebsitePattern = new(@"^[a-zA-Z0-9.-]+(:[0-9]{1,5})?$", "网站域名格式不正确");

    /// <summary>
    /// 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName，@PermitAll + @TenantIgnore。
    /// </summary>
    [EndpointSummary("使用租户名，获得租户编号")]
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
    [EndpointSummary("获取租户精简信息列表")]
    [HttpGet("simple-list")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<IReadOnlyList<TenantRespVO>>> GetTenantSimpleListAsync()
    {
        var list = await tenantService.GetTenantListByStatusAsync(CommonStatus.Enable, HttpContext.RequestAborted);
        return CommonResult.Success(list);
    }

    /// <summary>
    /// 使用域名获得租户；不存在或已禁用时 data 为 null。Java：TenantController#getTenantByWebsite，@PermitAll + @TenantIgnore。
    /// </summary>
    [EndpointSummary("使用域名，获得租户信息")]
    [HttpGet("get-by-website")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<TenantRespVO?>> GetTenantByWebsiteAsync([RequestParam("website")] string website)
    {
        return CommonResult.Success<TenantRespVO?>(await GetEnabledTenantByWebsiteAsync(website));
    }

    /// <summary>AppTenantController#getTenantByWebsite 只返回编号和租户名。</summary>
    [Tags("用户 App - 租户")]
    [EndpointSummary("使用域名，获得租户信息")]
    [HttpGet("/app-api/system/tenant/get-by-website")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CommonResult<AppTenantRespVO?>> GetAppTenantByWebsiteAsync([RequestParam("website")] string website)
    {
        var tenant = await GetEnabledTenantByWebsiteAsync(website);
        return CommonResult.Success<AppTenantRespVO?>(tenant is null ? null : new AppTenantRespVO(tenant.Id, tenant.Name));
    }

    private Task<TenantRespVO?> GetEnabledTenantByWebsiteAsync(string website)
    {
        if (!WebsitePattern.IsValid(website))
        {
            // 构造参数里的文案存在 ErrorMessageString 里，ErrorMessage 属性为 null
            throw ServiceException.InvalidParam(WebsitePattern.FormatErrorMessage("website"));
        }
        return tenantService.GetEnabledTenantByWebsiteAsync(website, HttpContext.RequestAborted);
    }

    [EndpointSummary("创建租户")]
    [HttpPost("create")]
    [PreAuthorize("system:tenant:create")]
    public async Task<CommonResult<long>> CreateTenantAsync([FromBody] TenantSaveReqVO createReqVO) =>
        CommonResult.Success(await manageService.CreateTenantAsync(HttpContext.GetOperateLogRequest(), createReqVO));

    [EndpointSummary("更新租户")]
    [HttpPut("update")]
    [PreAuthorize("system:tenant:update")]
    public async Task<CommonResult<bool>> UpdateTenantAsync([FromBody] TenantSaveReqVO updateReqVO)
    {
        await manageService.UpdateTenantAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除租户")]
    [HttpDelete("delete")]
    [PreAuthorize("system:tenant:delete")]
    public async Task<CommonResult<bool>> DeleteTenantAsync([RequestParam("id")] long id)
    {
        await manageService.DeleteTenantAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除租户")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:tenant:delete")]
    public async Task<CommonResult<bool>> DeleteTenantListAsync([RequestParam("ids")] LongList ids)
    {
        await manageService.DeleteTenantListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得租户")]
    [HttpGet("get")]
    [PreAuthorize("system:tenant:query")]
    public async Task<CommonResult<TenantRespVO?>> GetTenantAsync([RequestParam("id")] long id) =>
        CommonResult.Success<TenantRespVO?>(await manageService.GetTenantAsync(id));

    [EndpointSummary("获得租户分页")]
    [HttpGet("page")]
    [PreAuthorize("system:tenant:query")]
    public async Task<CommonResult<PageResult<TenantRespVO>>> GetTenantPageAsync([FromQueryObject] TenantPageReqVO pageVO) =>
        CommonResult.Success(await manageService.GetTenantPageAsync(pageVO));

    [EndpointSummary("导出租户 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:tenant:export")]
    public async Task<IActionResult> ExportTenantExcelAsync([FromQueryObject] TenantPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await manageService.GetTenantPageAsync(exportReqVO)).List;
        return excel.Download(TenantExcel.FileName, TenantExcel.SheetName, TenantExcel.Columns, list);
    }
}
