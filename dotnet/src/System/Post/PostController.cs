using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Post;

[ApiController]
[Route("admin-api/system/post")]
public sealed class PostController(IPostService postService, ExcelExporter excel) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:post:create")]
    public async Task<CommonResult<long>> CreatePostAsync([FromBody] PostSaveReqVO createReqVO)
    {
        var id = await postService.CreatePostAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
    [PreAuthorize("system:post:update")]
    public async Task<CommonResult<bool>> UpdatePostAsync([FromBody] PostSaveReqVO updateReqVO)
    {
        await postService.UpdatePostAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:post:delete")]
    public async Task<CommonResult<bool>> DeletePostAsync([RequestParam("id")] long id)
    {
        await postService.DeletePostAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:post:delete")]
    public async Task<CommonResult<bool>> DeletePostListAsync([RequestParam("ids")] LongList ids)
    {
        await postService.DeletePostListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("system:post:query")]
    public async Task<CommonResult<PostRespVO?>> GetPostAsync([RequestParam("id")] long id) =>
        CommonResult.Success<PostRespVO?>(await postService.GetPostAsync(HttpContext.GetTenantScope(), id));

    /// <summary>只要开启状态的岗位；只要求登录。</summary>
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<PostSimpleRespVO>>> GetSimplePostListAsync() =>
        CommonResult.Success(await postService.GetSimplePostListAsync(HttpContext.GetTenantScope()));

    [HttpGet("page")]
    [PreAuthorize("system:post:query")]
    public async Task<CommonResult<PageResult<PostRespVO>>> GetPostPageAsync([FromQueryObject] PostPageReqVO pageReqVO) =>
        CommonResult.Success(await postService.GetPostPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [HttpGet("export-excel")]
    [PreAuthorize("system:post:export")]
    public async Task<IActionResult> ExportPostListAsync([FromQueryObject] PostPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await postService.GetPostPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(PostExcel.FileName, PostExcel.SheetName, PostExcel.Columns, list);
    }
}
