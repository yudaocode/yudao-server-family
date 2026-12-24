using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.OAuth2;

[ApiController]
[Tags("管理后台 - OAuth2.0 授权")]
[Route("admin-api/system/oauth2")]
public sealed class OAuth2OpenController(IOAuth2OpenService openService) : ControllerBase
{
    /// <summary>
    /// 签发访问令牌，支持 authorization_code、password、client_credentials、refresh_token。客户端凭据放 Basic 请求头，或 client_id、client_secret 参数。
    /// </summary>
    [EndpointSummary("获得访问令牌")]
    [HttpPost("token")]
    [PermitAll]
    public async Task<CommonResult<OAuth2OpenAccessTokenRespVO>> PostAccessTokenAsync(
        [RequestParam("grant_type")] string grantType,
        [RequestParam("code", Required = false)] string? code,
        [RequestParam("redirect_uri", Required = false)] string? redirectUri,
        [RequestParam("state", Required = false)] string? state,
        [RequestParam("username", Required = false)] string? username,
        [RequestParam("password", Required = false)] string? password,
        [RequestParam("scope", Required = false)] string? scope,
        [RequestParam("refresh_token", Required = false)] string? refreshToken)
    {
        // 授权类型先于客户端凭据校验，两者都不对时报授权类型
        CheckTokenGrantType(grantType);
        var request = new OAuth2TokenRequest(grantType, code, redirectUri, state, username, password, scope, refreshToken);
        return CommonResult.Success(await openService.PostAccessTokenAsync(HttpContext.GetTenantScope(), ClientOf(),
            await ObtainBasicAuthorizationAsync(), request));
    }

    /// <summary>删除访问令牌，令牌不存在或不属于该客户端时返回 false。</summary>
    [EndpointSummary("删除访问令牌")]
    [HttpDelete("token")]
    [PermitAll]
    public async Task<CommonResult<bool>> RevokeTokenAsync([RequestParam("token")] string token) =>
        CommonResult.Success(await openService.RevokeTokenAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUser()?.Id,
            await ObtainBasicAuthorizationAsync(), token));

    [EndpointSummary("校验访问令牌")]
    [HttpPost("check-token")]
    [PermitAll]
    public async Task<CommonResult<OAuth2OpenCheckTokenRespVO>> CheckTokenAsync([RequestParam("token")] string token) =>
        CommonResult.Success(await openService.CheckTokenAsync(await ObtainBasicAuthorizationAsync(), token));

    [EndpointSummary("获得授权信息")]
    [HttpGet("authorize")]
    public async Task<CommonResult<OAuth2OpenAuthorizeInfoRespVO>> AuthorizeAsync([RequestParam("clientId")] string clientId) =>
        CommonResult.Success(await openService.GetAuthorizeInfoAsync(HttpContext.GetTenantScope(), HttpContext.GetRequiredLoginUser().Id, clientId));

    /// <summary>申请授权，返回要跳转的地址。自动授权不通过时 data 为 null，前端留在授权页。</summary>
    [EndpointSummary("申请授权")]
    [HttpPost("authorize")]
    public async Task<CommonResult<string?>> ApproveOrDenyAsync(
        [RequestParam("response_type")] string responseType,
        [RequestParam("client_id")] string clientId,
        [RequestParam("scope", Required = false)] string? scope,
        [RequestParam("redirect_uri")] string redirectUri,
        [RequestParam("auto_approve")] bool? autoApprove,
        [RequestParam("state", Required = false)] string? state)
    {
        var request = new OAuth2AuthorizeRequest(responseType, clientId, scope, redirectUri, autoApprove == true, state);
        return CommonResult.Success<string?>(await openService.ApproveOrDenyAsync(HttpContext.GetTenantScope(), HttpContext.GetRequiredLoginUser().Id, request));
    }

    private static void CheckTokenGrantType(string grantType)
    {
        switch (grantType)
        {
            case OAuth2GrantType.AuthorizationCode or OAuth2GrantType.Password or OAuth2GrantType.ClientCredentials or OAuth2GrantType.RefreshToken:
                return;
            case OAuth2GrantType.Implicit:
                throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "Token 接口不支持 implicit 授权模式");
            default:
                throw new ServiceException(GlobalErrorCodes.BadRequest.Code, $"未知授权类型({grantType})");
        }
    }

    private async Task<OAuth2ClientCredential> ObtainBasicAuthorizationAsync()
    {
        var (clientId, clientSecret) = OAuth2Utils.ParseBasicHeader(HttpContext.Request.Headers.Authorization.ToString())
            ?? (await ServletParameters.GetAsync(HttpContext, "client_id") ?? "", await ServletParameters.GetAsync(HttpContext, "client_secret") ?? "");
        return clientId.Length > 0 && clientSecret.Length > 0
            ? new OAuth2ClientCredential(clientId, clientSecret)
            : throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "client_id 或 client_secret 未正确传递");
    }

    private AuthClient ClientOf() => new(HttpContext.GetClientIp(), HttpContext.GetUserAgent(), HttpContext.GetLoginUser()?.Id);
}
