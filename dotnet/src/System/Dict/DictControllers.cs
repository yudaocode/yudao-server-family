using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Dict;

[ApiController]
[Tags("管理后台 - 字典类型")]
[Route("admin-api/system/dict-type")]
public sealed class DictTypeController(IDictTypeService dictTypeService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("创建字典类型")]
    [HttpPost("create")]
    [PreAuthorize("system:dict:create")]
    public async Task<CommonResult<long>> CreateDictTypeAsync([FromBody] DictTypeSaveReqVO createReqVO) =>
        CommonResult.Success(await dictTypeService.CreateDictTypeAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("修改字典类型")]
    [HttpPut("update")]
    [PreAuthorize("system:dict:update")]
    public async Task<CommonResult<bool>> UpdateDictTypeAsync([FromBody] DictTypeSaveReqVO updateReqVO)
    {
        await dictTypeService.UpdateDictTypeAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除字典类型")]
    [HttpDelete("delete")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictTypeAsync([RequestParam("id")] long id)
    {
        await dictTypeService.DeleteDictTypeAsync(id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除字典类型")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictTypeListAsync([RequestParam("ids")] LongList ids)
    {
        await dictTypeService.DeleteDictTypeListAsync(ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得字典类型的分页列表")]
    [HttpGet("page")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<PageResult<DictTypeRespVO>>> PageDictTypesAsync([FromQueryObject] DictTypePageReqVO pageReqVO) =>
        CommonResult.Success(await dictTypeService.GetDictTypePageAsync(pageReqVO));

    [EndpointSummary("/查询字典类型详细")]
    [HttpGet("get")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<DictTypeRespVO?>> GetDictTypeAsync([RequestParam("id")] long id) =>
        CommonResult.Success<DictTypeRespVO?>(await dictTypeService.GetDictTypeAsync(id));

    /// <summary>权限码按 Java 原样是 system:dict:query（不是 export）。</summary>
    [EndpointSummary("导出数据类型")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:dict:query")]
    public async Task<IActionResult> ExportDictTypeExcelAsync([FromQueryObject] DictTypePageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await dictTypeService.GetDictTypePageAsync(exportReqVO)).List;
        return excel.Download(DictTypeExcel.FileName, DictTypeExcel.SheetName, DictTypeExcel.Columns, list);
    }

    /// <summary>无需权限码，前端全局都需要；只要求登录。</summary>
    [EndpointSummary("获得全部字典类型列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DictTypeSimpleRespVO>>> GetSimpleDictTypeListAsync() =>
        CommonResult.Success(await dictTypeService.GetSimpleDictTypeListAsync());
}

[ApiController]
[Tags("管理后台 - 字典数据")]
[Route("admin-api/system/dict-data")]
public sealed class DictDataController(IDictDataService dictDataService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("新增字典数据")]
    [HttpPost("create")]
    [PreAuthorize("system:dict:create")]
    public async Task<CommonResult<long>> CreateDictDataAsync([FromBody] DictDataSaveReqVO createReqVO) =>
        CommonResult.Success(await dictDataService.CreateDictDataAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("修改字典数据")]
    [HttpPut("update")]
    [PreAuthorize("system:dict:update")]
    public async Task<CommonResult<bool>> UpdateDictDataAsync([FromBody] DictDataSaveReqVO updateReqVO)
    {
        await dictDataService.UpdateDictDataAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除字典数据")]
    [HttpDelete("delete")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictDataAsync([RequestParam("id")] long id)
    {
        await dictDataService.DeleteDictDataAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除字典数据")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:dict:delete")]
    public async Task<CommonResult<bool>> DeleteDictDataListAsync([RequestParam("ids")] LongList ids)
    {
        await dictDataService.DeleteDictDataListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    /// <summary>无需权限码，前端全局都需要；只要求登录。</summary>
    [EndpointSummary("获得全部字典数据列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<IReadOnlyList<DictDataSimpleRespVO>>> GetSimpleDictDataListAsync() =>
        CommonResult.Success(await dictDataService.GetSimpleDictDataListAsync());

    /// <summary>AppDictDataController#getDictDataListByType：免登录，仍需租户。</summary>
    [Tags("用户 App - 字典数据")]
    [EndpointSummary("根据字典类型查询字典数据信息")]
    [HttpGet("/app-api/system/dict-data/type")]
    [PermitAll]
    public async Task<CommonResult<IReadOnlyList<AppDictDataRespVO>>> GetDictDataListByTypeAsync([RequestParam("type")] string type) =>
        CommonResult.Success(await dictDataService.GetDictDataListByTypeAsync(type));

    [EndpointSummary("获得字典类型的分页")]
    [HttpGet("page")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<PageResult<DictDataRespVO>>> GetDictTypePageAsync([FromQueryObject] DictDataPageReqVO pageReqVO) =>
        CommonResult.Success(await dictDataService.GetDictDataPageAsync(pageReqVO));

    [EndpointSummary("导出字典数据")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:dict:export")]
    public async Task<IActionResult> ExportDictDataExcelAsync([FromQueryObject] DictDataPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await dictDataService.GetDictDataPageAsync(exportReqVO)).List;
        return excel.Download(DictDataExcel.FileName, DictDataExcel.SheetName, DictDataExcel.Columns, list);
    }

    [EndpointSummary("/查询字典数据详细")]
    [HttpGet("get")]
    [PreAuthorize("system:dict:query")]
    public async Task<CommonResult<DictDataRespVO?>> GetDictDataAsync([RequestParam("id")] long id) =>
        CommonResult.Success<DictDataRespVO?>(await dictDataService.GetDictDataAsync(id));
}
