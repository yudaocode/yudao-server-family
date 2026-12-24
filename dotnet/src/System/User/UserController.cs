using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Module.System.User;

[ApiController]
[Tags("管理后台 - 用户")]
[Route("admin-api/system/user")]
public sealed class UserController(IUserService userService, ExcelExporter excel, DictConverter dicts) : ControllerBase
{
    [EndpointSummary("新增用户")]
    [HttpPost("create")]
    [PreAuthorize("system:user:create")]
    public async Task<CommonResult<long>> CreateUserAsync([FromBody] UserSaveReqVO reqVO) =>
        CommonResult.Success(await userService.CreateUserAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetOperateLogRequest(), reqVO));

    [EndpointSummary("修改用户")]
    [HttpPut("update")]
    [PreAuthorize("system:user:update")]
    public async Task<CommonResult<bool>> UpdateUserAsync([FromBody] UserSaveReqVO reqVO)
    {
        await userService.UpdateUserAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetOperateLogRequest(), reqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除用户")]
    [HttpDelete("delete")]
    [PreAuthorize("system:user:delete")]
    public async Task<CommonResult<bool>> DeleteUserAsync([RequestParam("id")] long id)
    {
        await userService.DeleteUserAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetOperateLogRequest(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除用户")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:user:delete")]
    public async Task<CommonResult<bool>> DeleteUserListAsync([RequestParam("ids")] LongList ids)
    {
        await userService.DeleteUserListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("重置用户密码")]
    [HttpPut("update-password")]
    [PreAuthorize("system:user:update-password")]
    public async Task<CommonResult<bool>> UpdateUserPasswordAsync([FromBody] UserUpdatePasswordReqVO reqVO)
    {
        await userService.UpdateUserPasswordAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetOperateLogRequest(),
            reqVO.Id!.Value, reqVO.Password!);
        return CommonResult.Success(true);
    }

    [EndpointSummary("修改用户状态")]
    [HttpPut("update-status")]
    [PreAuthorize("system:user:update")]
    public async Task<CommonResult<bool>> UpdateUserStatusAsync([FromBody] UserUpdateStatusReqVO reqVO)
    {
        await userService.UpdateUserStatusAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), HttpContext.GetLoginUserId(),
            reqVO.Id!.Value, reqVO.Status!.Value);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得用户分页列表")]
    [HttpGet("page")]
    [PreAuthorize("system:user:query")]
    public async Task<CommonResult<PageResult<UserRespVO>>> GetUserPageAsync([FromQueryObject] UserPageReqVO pageReqVO) =>
        CommonResult.Success(await userService.GetUserPageAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), pageReqVO));

    [EndpointSummary("获得用户详情列表")]
    [HttpGet("list")]
    [PreAuthorize("system:user:query")]
    public async Task<CommonResult<IReadOnlyList<UserRespVO>>> GetUserListAsync([RequestParam("ids")] LongList ids) =>
        CommonResult.Success(await userService.GetUserListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), ids));

    /// <summary>只包含开启的用户，可按部门筛选；只要求登录。</summary>
    [EndpointSummary("获取用户精简信息列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<UserSimpleRespVO>>> GetSimpleUserListAsync([RequestParam("deptId", Required = false)] long? deptId) =>
        CommonResult.Success(await userService.GetSimpleUserListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), deptId));

    [EndpointSummary("获得用户详情")]
    [HttpGet("get")]
    [PreAuthorize("system:user:query")]
    public async Task<CommonResult<UserRespVO?>> GetUserAsync([RequestParam("id")] long id) =>
        CommonResult.Success<UserRespVO?>(await userService.GetUserAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), id));

    [EndpointSummary("导出用户")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:user:export")]
    public async Task<IActionResult> ExportUserListAsync([FromQueryObject] UserPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await userService.GetUserPageAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), exportReqVO)).List;
        return excel.Download(UserExcel.ExportFileName, UserExcel.ExportSheetName, UserExcel.ExportColumns, list);
    }

    /// <summary>只要求登录。</summary>
    [EndpointSummary("获得导入用户模板")]
    [HttpGet("get-import-template")]
    public IActionResult ImportTemplate() =>
        excel.Download(UserExcel.TemplateFileName, UserExcel.TemplateSheetName, UserExcel.TemplateColumns, UserExcel.TemplateRows());

    /// <summary>
    /// file 必填（multipart），没有名为 file 的文件部件时按系统异常；updateSupport 可在查询串或表单字段。先读完整个工作簿再入库：读取失败
    /// （损坏、不支持的格式、Long 列无法转换）是系统异常，没有任何行入库。
    /// </summary>
    [EndpointSummary("导入用户")]
    [HttpPost("import")]
    [PreAuthorize("system:user:import")]
    public async Task<CommonResult<UserImportRespVO>> ImportExcelAsync(
        [RequestParam("updateSupport", Required = false, DefaultValue = "false")] bool updateSupport)
    {
        var form = await ServletMultipart.GetAsync(HttpContext);
        // Java 缺文件部件抛 MissingServletRequestPartException，不是 multipart 时抛 MultipartException，都没有专门的处理
        var file = form?.GetFile("file") ?? throw new InvalidOperationException("导入用户的请求没有名为 file 的文件部件");
        IReadOnlyList<UserImportExcelVO> list;
        var content = file.OpenRead();
        await using (content)
        {
            list = await UserExcel.ReadAsync(XlsxReader.Read(content), dicts, HttpContext.RequestAborted);
        }
        return CommonResult.Success(await userService.ImportUserListAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetLoginUserId(), list, updateSupport));
    }

    /// <summary>只要求登录。</summary>
    [EndpointSummary("获得用户精简信息")]
    [HttpGet("get-simple")]
    public async Task<CommonResult<UserSimpleRespVO?>> GetSimpleUserAsync([RequestParam("id")] long id) =>
        CommonResult.Success<UserSimpleRespVO?>(await userService.GetSimpleUserAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(), id));

    /// <summary>只要求登录。</summary>
    [EndpointSummary("按昵称模糊搜索用户精简信息")]
    [HttpGet("list-by-nickname")]
    public async Task<CommonResult<IReadOnlyList<UserSimpleRespVO>>> GetSimpleUserListByNicknameAsync([RequestParam("nickname")] string nickname) =>
        CommonResult.Success(await userService.GetSimpleUserListByNicknameAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            nickname));
}
