using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Auth;

[ApiController]
[Tags("管理后台 - 认证")]
[Route("admin-api/system/auth")]
public sealed class AuthController(IAuthService authService) : ControllerBase
{
    /// <summary>
    /// 使用账号密码登录。Java：AuthController#login，@PermitAll（类上没有 @TenantIgnore：免登录接口也要求租户）。
    /// </summary>
    [EndpointSummary("使用账号密码登录")]
    [HttpPost("login")]
    [PermitAll]
    public async Task<CommonResult<AuthLoginRespVO>> LoginAsync([FromBody] AuthLoginReqVO req)
    {
        var resp = await authService.LoginAsync(HttpContext.GetTenantScope(), ClientOf(), req);
        return CommonResult.Success(resp);
    }

    /// <summary>
    /// 登出系统，令牌不存在也返回 true。令牌取自 Authorization 请求头，或 token 参数（查询串、表单体）。Java：AuthController#logout，@PermitAll。
    /// </summary>
    [EndpointSummary("登出系统")]
    [HttpPost("logout")]
    [PermitAll]
    public async Task<CommonResult<bool>> LogoutAsync()
    {
        var accessToken = await HttpContext.ObtainAuthorizationAsync();
        if (!StringUtils.IsBlank(accessToken))
        {
            await authService.LogoutAsync(HttpContext.GetTenantScope(), ClientOf(), accessToken, LoginLogType.LogoutSelf);
        }
        return CommonResult.Success(true);
    }

    /// <summary>
    /// 刷新令牌，refreshToken 可放查询串或表单。Java：AuthController#refreshToken，@PermitAll。
    /// </summary>
    [EndpointSummary("刷新令牌")]
    [HttpPost("refresh-token")]
    [PermitAll]
    public async Task<CommonResult<AuthLoginRespVO>> RefreshTokenAsync([RequestParam("refreshToken")] string refreshToken)
    {
        var resp = await authService.RefreshTokenAsync(HttpContext.GetTenantScope(), ClientOf(), refreshToken);
        return CommonResult.Success(resp);
    }

    /// <summary>
    /// 社交授权的跳转地址，type、redirectUri 都必填。Java：AuthController#socialLogin，@PermitAll。
    /// </summary>
    [EndpointSummary("社交授权的跳转")]
    [HttpGet("social-auth-redirect")]
    [PermitAll]
    public async Task<CommonResult<string>> SocialLoginAsync([RequestParam("type")] int type, [RequestParam("redirectUri")] string redirectUri) =>
        CommonResult.Success(await authService.GetSocialAuthorizeUrlAsync(HttpContext.GetTenantScope(), type, redirectUri));

    /// <summary>
    /// 社交快捷登录，使用 code 授权码。Java：AuthController#socialQuickLogin，@PermitAll。
    /// </summary>
    [EndpointSummary("社交快捷登录，使用 code 授权码")]
    [HttpPost("social-login")]
    [PermitAll]
    public async Task<CommonResult<AuthLoginRespVO>> SocialQuickLoginAsync([FromBody] AuthSocialLoginReqVO reqVO) =>
        CommonResult.Success(await authService.SocialLoginAsync(HttpContext.GetTenantScope(), ClientOf(), reqVO));

    /// <summary>
    /// 获取登录用户的权限信息，用户不存在时 data 为 null。Java：AuthController#getPermissionInfo。
    /// </summary>
    [EndpointSummary("获取登录用户的权限信息")]
    [HttpGet("get-permission-info")]
    public async Task<CommonResult<AuthPermissionInfoRespVO?>> GetPermissionInfoAsync()
    {
        var info = await authService.GetPermissionInfoAsync(HttpContext.GetTenantScope(), HttpContext.GetRequiredLoginUser().Id);
        return CommonResult.Success<AuthPermissionInfoRespVO?>(info);
    }

    /// <summary>
    /// 注册用户。Java：AuthController#register，@PermitAll。
    /// </summary>
    [EndpointSummary("注册用户")]
    [HttpPost("register")]
    [PermitAll]
    public async Task<CommonResult<AuthLoginRespVO>> RegisterAsync([FromBody] AuthRegisterReqVO registerReqVO) =>
        CommonResult.Success(await authService.RegisterAsync(HttpContext.GetTenantScope(), ClientOf(), registerReqVO));

    /// <summary>
    /// 生成扫码登录二维码。Java：AuthController#createAuthQrcode，@PermitAll，访问日志不记请求与响应（ApiRoutes 的 RequestDisabled）。
    /// </summary>
    [EndpointSummary("生成扫码登录二维码")]
    [HttpPost("create-qrcode")]
    [PermitAll]
    public async Task<CommonResult<AuthQrcodeCreateRespVO>> CreateAuthQrcodeAsync() =>
        CommonResult.Success(await authService.CreateQrcodeAsync(HttpContext.GetTenantScope()));

    /// <summary>
    /// 手机确认扫码登录，绑定当前登录用户。Java：AuthController#confirmAuthQrcode（需要登录）。
    /// </summary>
    [EndpointSummary("手机确认扫码登录")]
    [HttpPost("confirm-qrcode")]
    public async Task<CommonResult<bool>> ConfirmAuthQrcodeAsync([FromBody] AuthQrcodeConfirmReqVO reqVO)
    {
        await authService.ConfirmQrcodeAsync(HttpContext.GetTenantScope(), reqVO.QrcodeId!, HttpContext.GetRequiredLoginUser().Id);
        return CommonResult.Success(true);
    }

    /// <summary>
    /// 电脑轮询领取扫码登录结果。Java：AuthController#qrcodeLogin，@PermitAll，访问日志不记请求与响应。
    /// </summary>
    [EndpointSummary("电脑轮询领取扫码登录结果")]
    [HttpPost("qrcode-login")]
    [PermitAll]
    public async Task<CommonResult<AuthQrcodePollRespVO>> QrcodeLoginAsync([FromBody] AuthQrcodePollReqVO reqVO) =>
        CommonResult.Success(await authService.QrcodeLoginAsync(HttpContext.GetTenantScope(), ClientOf(), reqVO));

    /// <summary>
    /// 发送手机验证码。Java：AuthController#sendLoginSmsCode，@PermitAll。
    /// </summary>
    [EndpointSummary("发送手机验证码")]
    [HttpPost("send-sms-code")]
    [PermitAll]
    public async Task<CommonResult<bool>> SendLoginSmsCodeAsync([FromBody] AuthSmsSendReqVO reqVO)
    {
        await authService.SendSmsCodeAsync(HttpContext.GetTenantScope(), ClientOf(), reqVO);
        return CommonResult.Success(true);
    }

    /// <summary>
    /// 使用短信验证码登录。Java：AuthController#smsLogin，@PermitAll。
    /// </summary>
    [EndpointSummary("使用短信验证码登录")]
    [HttpPost("sms-login")]
    [PermitAll]
    public async Task<CommonResult<AuthLoginRespVO>> SmsLoginAsync([FromBody] AuthSmsLoginReqVO reqVO) =>
        CommonResult.Success(await authService.SmsLoginAsync(HttpContext.GetTenantScope(), ClientOf(), reqVO));

    /// <summary>
    /// 通过短信验证码重置密码。Java：AuthController#resetPassword，@PermitAll。
    /// </summary>
    [EndpointSummary("重置密码")]
    [HttpPost("reset-password")]
    [PermitAll]
    public async Task<CommonResult<bool>> ResetPasswordAsync([FromBody] AuthResetPasswordReqVO reqVO)
    {
        await authService.ResetPasswordAsync(HttpContext.GetTenantScope(), ClientOf(), HttpContext.GetOperateLogRequest(), reqVO);
        return CommonResult.Success(true);
    }

    /// <summary>
    /// 请求方信息；请求带有效令牌时记下登录用户，作为审计字段的操作人。
    /// </summary>
    private AuthClient ClientOf() =>
        new(HttpContext.GetClientIp(), HttpContext.GetUserAgent(), HttpContext.GetLoginUser()?.Id);
}
