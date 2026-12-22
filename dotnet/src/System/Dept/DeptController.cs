using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Dept;

[ApiController]
[Tags("管理后台 - 部门")]
[Route("admin-api/system/dept")]
public sealed class DeptController(IDeptService deptService) : ControllerBase
{
    [EndpointSummary("创建部门")]
    [HttpPost("create")]
    [PreAuthorize("system:dept:create")]
    public async Task<CommonResult<long>> CreateDeptAsync([FromBody] DeptSaveReqVO createReqVO)
    {
        var id = await deptService.CreateDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [EndpointSummary("更新部门")]
    [HttpPut("update")]
    [PreAuthorize("system:dept:update")]
    public async Task<CommonResult<bool>> UpdateDeptAsync([FromBody] DeptSaveReqVO updateReqVO)
    {
        await deptService.UpdateDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除部门")]
    [HttpDelete("delete")]
    [PreAuthorize("system:dept:delete")]
    public async Task<CommonResult<bool>> DeleteDeptAsync([RequestParam("id")] long id)
    {
        await deptService.DeleteDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除部门")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:dept:delete")]
    public async Task<CommonResult<bool>> DeleteDeptListAsync([RequestParam("ids")] LongList ids)
    {
        await deptService.DeleteDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获取部门列表")]
    [HttpGet("list")]
    [PreAuthorize("system:dept:query")]
    public async Task<CommonResult<IReadOnlyList<DeptRespVO>>> GetDeptListAsync([FromQueryObject(Validate = false)] DeptListReqVO reqVO)
    {
        var list = await deptService.GetDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), reqVO);
        return CommonResult.Success(list);
    }

    /// <summary>只包含开启的部门，主要用于前端的下拉选项；只要求登录。</summary>
    [EndpointSummary("获取部门精简信息列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DeptSimpleRespVO>>> GetSimpleDeptListAsync()
    {
        var list = await deptService.GetSimpleDeptListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync());
        return CommonResult.Success(list);
    }

    [EndpointSummary("获得部门信息")]
    [HttpGet("get")]
    [PreAuthorize("system:dept:query")]
    public async Task<CommonResult<DeptRespVO?>> GetDeptAsync([RequestParam("id")] long id)
    {
        var dept = await deptService.GetDeptAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), id);
        return CommonResult.Success<DeptRespVO?>(dept);
    }
}
