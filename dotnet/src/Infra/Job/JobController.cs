using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Job;

[ApiController]
[Tags("管理后台 - 定时任务")]
[Route("admin-api/infra/job")]
public sealed class JobController(IJobService jobService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("创建定时任务")]
    [HttpPost("create")]
    [PreAuthorize("infra:job:create")]
    public async Task<CommonResult<long>> CreateJobAsync([FromBody] JobSaveReqVO createReqVO) =>
        CommonResult.Success(await jobService.CreateJobAsync(HttpContext.GetLoginUserId(), createReqVO, CancellationToken.None));

    [EndpointSummary("更新定时任务")]
    [HttpPut("update")]
    [PreAuthorize("infra:job:update")]
    public async Task<CommonResult<bool>> UpdateJobAsync([FromBody] JobSaveReqVO updateReqVO)
    {
        await jobService.UpdateJobAsync(HttpContext.GetLoginUserId(), updateReqVO, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("更新定时任务的状态")]
    [HttpPut("update-status")]
    [PreAuthorize("infra:job:update")]
    public async Task<CommonResult<bool>> UpdateJobStatusAsync([RequestParam("id")] long id, [RequestParam("status")] int status)
    {
        await jobService.UpdateJobStatusAsync(HttpContext.GetLoginUserId(), id, status, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除定时任务")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:job:delete")]
    public async Task<CommonResult<bool>> DeleteJobAsync([RequestParam("id")] long id)
    {
        await jobService.DeleteJobAsync(HttpContext.GetLoginUserId(), id, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除定时任务")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:job:delete")]
    public async Task<CommonResult<bool>> DeleteJobListAsync([RequestParam("ids")] LongList ids)
    {
        await jobService.DeleteJobListAsync(HttpContext.GetLoginUserId(), ids, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("触发定时任务")]
    [HttpPut("trigger")]
    [PreAuthorize("infra:job:trigger")]
    public async Task<CommonResult<bool>> TriggerJobAsync([RequestParam("id")] long id)
    {
        await jobService.TriggerJobAsync(id, CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("同步定时任务")]
    [HttpPost("sync")]
    [PreAuthorize("infra:job:create")]
    public async Task<CommonResult<bool>> SyncJobAsync()
    {
        await jobService.SyncJobAsync(CancellationToken.None);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得定时任务")]
    [HttpGet("get")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<JobRespVO?>> GetJobAsync([RequestParam("id")] long id) =>
        CommonResult.Success<JobRespVO?>(await jobService.GetJobAsync(id));

    [EndpointSummary("获得定时任务分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<PageResult<JobRespVO>>> GetJobPageAsync([FromQueryObject] JobPageReqVO pageVO) =>
        CommonResult.Success(await jobService.GetJobPageAsync(pageVO));

    [EndpointSummary("导出定时任务 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:job:export")]
    public async Task<IActionResult> ExportJobExcelAsync([FromQueryObject] JobPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await jobService.GetJobPageAsync(exportReqVO)).List;
        return excel.Download(JobExcel.FileName, JobExcel.SheetName, JobExcel.Columns, list);
    }

    [EndpointSummary("获得定时任务的下 n 次执行时间")]
    [HttpGet("get_next_times")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<List<DateTime>>> GetJobNextTimesAsync([RequestParam("id")] long id,
        [RequestParam("count", Required = false, DefaultValue = "5")] int count) =>
        CommonResult.Success(await jobService.GetJobNextTimesAsync(id, count));
}
