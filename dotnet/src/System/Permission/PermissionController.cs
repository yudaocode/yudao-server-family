using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Permission.Grant;

namespace Yudao.Module.System.Permission;

[ApiController]
[Route("admin-api/system/permission")]
public sealed class PermissionController(IPermissionAssignService permissionService) : ControllerBase
{
    [HttpGet("list-role-menus")]
    [PreAuthorize("system:permission:assign-role-menu")]
    public async Task<CommonResult<IReadOnlyList<long>>> GetRoleMenuListAsync([RequestParam("roleId")] long roleId) =>
        CommonResult.Success(await permissionService.GetRoleMenuIdsAsync(HttpContext.GetTenantScope(), roleId));

    [HttpPost("assign-role-menu")]
    [PreAuthorize("system:permission:assign-role-menu")]
    public async Task<CommonResult<bool>> AssignRoleMenuAsync([FromBody] PermissionAssignRoleMenuReqVO reqVO)
    {
        await permissionService.AssignRoleMenuAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), reqVO);
        return CommonResult.Success(true);
    }

    [HttpPost("assign-role-data-scope")]
    [PreAuthorize("system:permission:assign-role-data-scope")]
    public async Task<CommonResult<bool>> AssignRoleDataScopeAsync([FromBody] PermissionAssignRoleDataScopeReqVO reqVO)
    {
        await permissionService.AssignRoleDataScopeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), reqVO);
        return CommonResult.Success(true);
    }

    [HttpGet("list-user-roles")]
    [PreAuthorize("system:permission:assign-user-role")]
    public async Task<CommonResult<IReadOnlyList<long>>> ListAdminRolesAsync([RequestParam("userId")] long userId) =>
        CommonResult.Success(await permissionService.GetUserRoleIdsAsync(HttpContext.GetTenantScope(), userId));

    [HttpPost("assign-user-role")]
    [PreAuthorize("system:permission:assign-user-role")]
    public async Task<CommonResult<bool>> AssignUserRoleAsync([FromBody] PermissionAssignUserRoleReqVO reqVO)
    {
        await permissionService.AssignUserRoleAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), reqVO);
        return CommonResult.Success(true);
    }
}
