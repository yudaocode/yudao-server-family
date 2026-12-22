using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Captcha;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;

namespace Yudao.Module.System.Captcha;

/// <summary>
/// 管理后台 - 验证码，对应 Java CaptchaController（@PermitAll + @TenantIgnore），返回 AJ-Captcha 原生的 ResponseModel，
/// 不包 CommonResult。一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。
/// </summary>
[ApiController]
[Tags("管理后台 - 验证码")]
[Route("admin-api/system/captcha")]
public sealed class CaptchaController(CaptchaEngine engine) : ControllerBase
{
    /// <summary>
    /// 获得验证码。Java：CaptchaController#get。
    /// </summary>
    [EndpointSummary("获得验证码")]
    [HttpPost("get")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CaptchaResponseModel> GetAsync([FromBody] CaptchaReqVO req)
    {
        _ = req;
        var (generated, error) = await engine.GetAsync(HttpContext.RequestAborted);
        if (error is not null || generated is null)
        {
            return CaptchaResponseModel.Failure(error!);
        }
        return CaptchaResponseModel.SuccessData(new CaptchaVO
        {
            SecretKey = generated.SecretKey,
            OriginalImageBase64 = generated.OriginalImageBase64,
            JigsawImageBase64 = generated.JigsawImageBase64,
            WordList = generated.WordList,
            Token = generated.Token,
        });
    }

    /// <summary>
    /// 校验验证码。成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）。
    /// 单一类型模式没有前置的 token 判空：token 为 null 时按 <c>RUNNING:CAPTCHA:null</c> 查不到处理。Java：CaptchaController#check。
    /// </summary>
    [EndpointSummary("校验验证码")]
    [HttpPost("check")]
    [PermitAll]
    [TenantIgnore]
    public async Task<CaptchaResponseModel> CheckAsync([FromBody] CaptchaReqVO req)
    {
        var error = await engine.CheckAsync(req.Token ?? "null", req.PointJson, HttpContext.RequestAborted);
        if (error is not null)
        {
            return CaptchaResponseModel.Failure(error);
        }
        return CaptchaResponseModel.SuccessData(new CaptchaVO
        {
            CaptchaId = req.CaptchaId,
            ProjectCode = req.ProjectCode,
            CaptchaType = req.CaptchaType,
            CaptchaOriginalPath = req.CaptchaOriginalPath,
            CaptchaFontType = req.CaptchaFontType,
            CaptchaFontSize = req.CaptchaFontSize,
            SecretKey = req.SecretKey,
            OriginalImageBase64 = req.OriginalImageBase64,
            JigsawImageBase64 = req.JigsawImageBase64,
            PointJson = req.PointJson,
            Token = req.Token,
            Result = true,
            CaptchaVerification = req.CaptchaVerification,
            Ts = req.Ts,
        });
    }
}

/// <summary>
/// AJ CaptchaVO 的请求读取部分：只读标量字段，point、pointList、wordList 等结构字段不读取，未知字段忽略。
/// </summary>
public sealed class CaptchaReqVO
{
    public string? CaptchaId { get; set; }

    public string? ProjectCode { get; set; }

    public string? CaptchaType { get; set; }

    public string? CaptchaOriginalPath { get; set; }

    public string? CaptchaFontType { get; set; }

    public int? CaptchaFontSize { get; set; }

    public string? SecretKey { get; set; }

    public string? OriginalImageBase64 { get; set; }

    public string? JigsawImageBase64 { get; set; }

    public string? PointJson { get; set; }

    public string? Token { get; set; }

    public bool? Result { get; set; }

    public string? CaptchaVerification { get; set; }

    public string? ClientUid { get; set; }

    public long? Ts { get; set; }
}

/// <summary>
/// AJ CaptchaVO 的输出：字段顺序与 Java 声明一致，空值输出 null。
/// </summary>
public sealed class CaptchaVO
{
    public string? CaptchaId { get; init; }

    public string? ProjectCode { get; init; }

    public string? CaptchaType { get; init; }

    public string? CaptchaOriginalPath { get; init; }

    public string? CaptchaFontType { get; init; }

    public int? CaptchaFontSize { get; init; }

    public string? SecretKey { get; init; }

    public string? OriginalImageBase64 { get; init; }

    public object? Point { get; init; }

    public string? JigsawImageBase64 { get; init; }

    public IReadOnlyList<string>? WordList { get; init; }

    public object? PointList { get; init; }

    public string? PointJson { get; init; }

    public string? Token { get; init; }

    public bool Result { get; init; }

    public string? CaptchaVerification { get; init; }

    public string? ClientUid { get; init; }

    public long? Ts { get; init; }

    public string? BrowserInfo { get; init; }
}

/// <summary>
/// AJ ResponseModel：{repCode, repMsg, repData, success}，HTTP 200。
/// </summary>
public sealed class CaptchaResponseModel
{
    public string RepCode { get; init; } = "";

    public string? RepMsg { get; init; }

    public CaptchaVO? RepData { get; init; }

    public bool Success { get; init; }

    internal static CaptchaResponseModel SuccessData(CaptchaVO data) => new() { RepCode = "0000", RepData = data, Success = true };

    internal static CaptchaResponseModel Failure(CaptchaRepError error) => new() { RepCode = error.RepCode, RepMsg = error.RepMsg };
}
