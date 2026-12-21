using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Job;

[ApiController]
[Route("admin-api/infra/job-log")]
public sealed class JobLogController(IJobLogService jobLogService, ExcelExporter excel) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<JobLogRespVO?>> GetJobLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<JobLogRespVO?>(await jobLogService.GetJobLogAsync(id));

    [HttpGet("page")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<PageResult<JobLogRespVO>>> GetJobLogPageAsync([FromQueryObject] JobLogPageReqVO pageVO) =>
        CommonResult.Success(await jobLogService.GetJobLogPageAsync(pageVO));

    [HttpGet("export-excel")]
    [PreAuthorize("infra:job:export")]
    public async Task<IActionResult> ExportJobLogExcelAsync([FromQueryObject] JobLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await jobLogService.GetJobLogPageAsync(exportReqVO)).List;
        return excel.Download(JobLogExcel.FileName, JobLogExcel.SheetName, JobLogExcel.Columns, list);
    }
}
