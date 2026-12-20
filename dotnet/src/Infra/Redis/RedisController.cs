using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;

namespace Yudao.Module.Infra.Redis;

[ApiController]
[Route("admin-api/infra/redis")]
public sealed class RedisController(IRedisMonitorService redisMonitorService) : ControllerBase
{
    [HttpGet("get-monitor-info")]
    [PreAuthorize("infra:redis:get-monitor-info")]
    public async Task<CommonResult<RedisMonitorRespVO>> GetRedisMonitorInfoAsync() =>
        CommonResult.Success(await redisMonitorService.GetRedisMonitorInfoAsync());
}
