using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Ip;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Ip;

[ApiController]
[Tags("管理后台 - 地区")]
[Route("admin-api/system/area")]
public sealed class AreaController : ControllerBase
{
    /// <summary>IP 查到的地区编号不在 area.csv 里时的返回值。</summary>
    private const string UnknownArea = "未知";

    [EndpointSummary("获得地区树")]
    [HttpGet("tree")]
    public CommonResult<List<AreaNodeRespVO>> GetAreaTree() => CommonResult.Success(ChinaTree());

    /// <summary>中国下的省级地区树（管理端与 App 端同一份数据）。</summary>
    internal static List<AreaNodeRespVO> ChinaTree()
    {
        var china = AreaUtils.GetArea(Area.IdChina) ?? throw new InvalidOperationException("获取不到中国");
        return AreaNodeRespVO.Of(china.Children);
    }

    /// <summary>IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。</summary>
    [EndpointSummary("获得 IP 对应的地区名")]
    [HttpGet("get-by-ip")]
    public CommonResult<string> GetAreaByIp([RequestParam("ip")] string ip) =>
        CommonResult.Success(AreaUtils.Format(IpUtils.GetAreaId(ip)) ?? UnknownArea);
}
