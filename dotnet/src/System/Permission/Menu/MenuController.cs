using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Permission.Menu;

[ApiController]
[Route("admin-api/system/menu")]
public sealed class MenuController(IMenuService menuService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:menu:create")]
    public async Task<CommonResult<long>> CreateMenuAsync([FromBody] MenuSaveVO createReqVO) =>
        CommonResult.Success(await menuService.CreateMenuAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:menu:update")]
    public async Task<CommonResult<bool>> UpdateMenuAsync([FromBody] MenuSaveVO updateReqVO)
    {
        await menuService.UpdateMenuAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:menu:delete")]
    public async Task<CommonResult<bool>> DeleteMenuAsync([RequestParam("id")] long id)
    {
        await menuService.DeleteMenuAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:menu:delete")]
    public async Task<CommonResult<bool>> DeleteMenuListAsync([RequestParam("ids")] LongList ids)
    {
        await menuService.DeleteMenuListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("list")]
    [PreAuthorize("system:menu:query")]
    public async Task<CommonResult<IReadOnlyList<MenuRespVO>>> GetMenuListAsync([FromQueryObject(Validate = false)] MenuListReqVO reqVO) =>
        CommonResult.Success(await menuService.GetMenuListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUser(), reqVO));

    /// <summary>只包含开启的菜单；只要求登录。超级管理员不受租户套餐限制。</summary>
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<MenuSimpleRespVO>>> GetSimpleMenuListAsync() =>
        CommonResult.Success(await menuService.GetSimpleMenuListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUser()));

    [HttpGet("get")]
    [PreAuthorize("system:menu:query")]
    public async Task<CommonResult<MenuRespVO?>> GetMenuAsync([RequestParam("id")] long id) =>
        CommonResult.Success<MenuRespVO?>(await menuService.GetMenuAsync(id));
}
