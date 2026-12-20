using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Dict;

[ApiController]
[Route("admin-api/system/dict-type")]
public sealed class DictTypeController(IDictTypeService dictTypeService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:dict:create")]
    public async Task<CommonResult<long>> CreateDictTypeAsync([FromBody] DictTypeSaveReqVO createReqVO) =>
        CommonResult.Success(await dictTypeService.CreateDictTypeAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:dict:update")]
    public async Task<CommonResult<bool>> UpdateDictTypeAsync([FromBody] DictTypeSaveReqVO updateReqVO)
    {
        await dictTypeService.UpdateDictTypeAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictTypeAsync([RequestParam("id")] long id)
    {
        await dictTypeService.DeleteDictTypeAsync(id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictTypeListAsync([RequestParam("ids")] LongList ids)
    {
        await dictTypeService.DeleteDictTypeListAsync(ids);
        return CommonResult.Success(true);
    }

    [HttpGet("page")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<PageResult<DictTypeRespVO>>> PageDictTypesAsync([FromQueryObject] DictTypePageReqVO pageReqVO) =>
        CommonResult.Success(await dictTypeService.GetDictTypePageAsync(pageReqVO));

    [HttpGet("get")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<DictTypeRespVO?>> GetDictTypeAsync([RequestParam("id")] long id) =>
        CommonResult.Success<DictTypeRespVO?>(await dictTypeService.GetDictTypeAsync(id));

    /// <summary>无需权限码，前端全局都需要；只要求登录。</summary>
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DictTypeSimpleRespVO>>> GetSimpleDictTypeListAsync() =>
        CommonResult.Success(await dictTypeService.GetSimpleDictTypeListAsync());
}

[ApiController]
[Route("admin-api/system/dict-data")]
public sealed class DictDataController(IDictDataService dictDataService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:dict:create")]
    public async Task<CommonResult<long>> CreateDictDataAsync([FromBody] DictDataSaveReqVO createReqVO) =>
        CommonResult.Success(await dictDataService.CreateDictDataAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:dict:update")]
    public async Task<CommonResult<bool>> UpdateDictDataAsync([FromBody] DictDataSaveReqVO updateReqVO)
    {
        await dictDataService.UpdateDictDataAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictDataAsync([RequestParam("id")] long id)
    {
        await dictDataService.DeleteDictDataAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictDataListAsync([RequestParam("ids")] LongList ids)
    {
        await dictDataService.DeleteDictDataListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    /// <summary>无需权限码，前端全局都需要；只要求登录。</summary>
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DictDataSimpleRespVO>>> GetSimpleDictDataListAsync() =>
        CommonResult.Success(await dictDataService.GetSimpleDictDataListAsync());

    [HttpGet("page")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<PageResult<DictDataRespVO>>> GetDictTypePageAsync([FromQueryObject] DictDataPageReqVO pageReqVO) =>
        CommonResult.Success(await dictDataService.GetDictDataPageAsync(pageReqVO));

    [HttpGet("get")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<DictDataRespVO?>> GetDictDataAsync([RequestParam("id")] long id) =>
        CommonResult.Success<DictDataRespVO?>(await dictDataService.GetDictDataAsync(id));
}
