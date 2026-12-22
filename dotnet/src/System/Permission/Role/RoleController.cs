using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Permission.Role;

[ApiController]
[Tags("管理后台 - 角色")]
[Route("admin-api/system/role")]
public sealed class RoleController(IRoleService roleService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("创建角色")]
    [HttpPost("create")]
    [PreAuthorize("system:role:create")]
    public async Task<CommonResult<long>> CreateRoleAsync([FromBody] RoleSaveReqVO createReqVO) =>
        CommonResult.Success(await roleService.CreateRoleAsync(HttpContext.GetTenantScope(), HttpContext.GetOperateLogRequest(), createReqVO));

    [EndpointSummary("修改角色")]
    [HttpPut("update")]
    [PreAuthorize("system:role:update")]
    public async Task<CommonResult<bool>> UpdateRoleAsync([FromBody] RoleSaveReqVO updateReqVO)
    {
        await roleService.UpdateRoleAsync(HttpContext.GetTenantScope(), HttpContext.GetOperateLogRequest(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除角色")]
    [HttpDelete("delete")]
    [PreAuthorize("system:role:delete")]
    public async Task<CommonResult<bool>> DeleteRoleAsync([RequestParam("id")] long id)
    {
        await roleService.DeleteRoleAsync(HttpContext.GetTenantScope(), HttpContext.GetOperateLogRequest(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除角色")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:role:delete")]
    public async Task<CommonResult<bool>> DeleteRoleListAsync([RequestParam("ids")] LongList ids)
    {
        await roleService.DeleteRoleListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得角色信息")]
    [HttpGet("get")]
    [PreAuthorize("system:role:query")]
    public async Task<CommonResult<RoleRespVO?>> GetRoleAsync([RequestParam("id")] long id) =>
        CommonResult.Success<RoleRespVO?>(await roleService.GetRoleAsync(HttpContext.GetTenantScope(), id));

    /// <summary>RolePageReqVO 没有 @Valid：分页参数不校验（负数、空值按 MyBatis 分页插件的结果）。</summary>
    [EndpointSummary("获得角色分页")]
    [HttpGet("page")]
    [PreAuthorize("system:role:query")]
    public async Task<CommonResult<PageResult<RoleRespVO>>> GetRolePageAsync([FromQueryObject(Validate = false)] RolePageReqVO pageReqVO) =>
        CommonResult.Success(await roleService.GetRolePageAsync(HttpContext.GetTenantScope(), pageReqVO));

    /// <summary>导出的 RolePageReqVO 带 @Validated（page 接口没有），分页参数先校验，再改成 -1 取全量。</summary>
    [EndpointSummary("导出角色 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:role:export")]
    public async Task<IActionResult> ExportRoleExcelAsync([FromQueryObject] RolePageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await roleService.GetRolePageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(RoleExcel.FileName, RoleExcel.SheetName, RoleExcel.Columns, list);
    }

    /// <summary>只包含开启的角色；只要求登录。</summary>
    [EndpointSummary("获取角色精简信息列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<RoleRespVO>>> GetSimpleRoleListAsync() =>
        CommonResult.Success(await roleService.GetSimpleRoleListAsync(HttpContext.GetTenantScope()));
}
