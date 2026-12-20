using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Dept;

[ApiController]
[Route("admin-api/system/dept")]
public sealed class DeptController(IDeptService deptService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:dept:create")]
    public async Task<CommonResult<long>> CreateDeptAsync([FromBody] DeptSaveReqVO createReqVO)
    {
        var id = await deptService.CreateDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
    [PreAuthorize("system:dept:update")]
    public async Task<CommonResult<bool>> UpdateDeptAsync([FromBody] DeptSaveReqVO updateReqVO)
    {
        await deptService.UpdateDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:dept:delete")]
    public async Task<CommonResult<bool>> DeleteDeptAsync([RequestParam("id")] long id)
    {
        await deptService.DeleteDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:dept:delete")]
    public async Task<CommonResult<bool>> DeleteDeptListAsync([RequestParam("ids")] LongList ids)
    {
        await deptService.DeleteDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("list")]
    [PreAuthorize("system:dept:query")]
    public async Task<CommonResult<IReadOnlyList<DeptRespVO>>> GetDeptListAsync([FromQueryObject(Validate = false)] DeptListReqVO reqVO)
    {
        var list = await deptService.GetDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), reqVO);
        return CommonResult.Success(list);
    }

    /// <summary>只包含开启的部门，主要用于前端的下拉选项；只要求登录。</summary>
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DeptSimpleRespVO>>> GetSimpleDeptListAsync()
    {
        var list = await deptService.GetSimpleDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync());
        return CommonResult.Success(list);
    }

    [HttpGet("get")]
    [PreAuthorize("system:dept:query")]
    public async Task<CommonResult<DeptRespVO?>> GetDeptAsync([RequestParam("id")] long id)
    {
        var dept = await deptService.GetDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), id);
        return CommonResult.Success<DeptRespVO?>(dept);
    }
}
