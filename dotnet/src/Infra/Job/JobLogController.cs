using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Job;

[ApiController]
[Route("admin-api/infra/job-log")]
public sealed class JobLogController(IJobLogService jobLogService) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<JobLogRespVO?>> GetJobLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<JobLogRespVO?>(await jobLogService.GetJobLogAsync(id));

    [HttpGet("page")]
    [PreAuthorize("infra:job:query")]
    public async Task<CommonResult<PageResult<JobLogRespVO>>> GetJobLogPageAsync([FromQueryObject] JobLogPageReqVO pageVO) =>
        CommonResult.Success(await jobLogService.GetJobLogPageAsync(pageVO));
}
