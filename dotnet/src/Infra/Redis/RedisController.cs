using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;

namespace Yudao.Module.Infra.Redis;

[ApiController]
[Tags("管理后台 - Redis 监控")]
[Route("admin-api/infra/redis")]
public sealed class RedisController(IRedisMonitorService redisMonitorService) : ControllerBase
{
    [EndpointSummary("获得 Redis 监控信息")]
    [HttpGet("get-monitor-info")]
    [PreAuthorize("infra:redis:get-monitor-info")]
    public async Task<CommonResult<RedisMonitorRespVO>> GetRedisMonitorInfoAsync() =>
        CommonResult.Success(await redisMonitorService.GetRedisMonitorInfoAsync());
}
