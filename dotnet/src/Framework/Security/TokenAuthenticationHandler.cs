using System.Globalization;
using System.Security.Claims;
using System.Text.Encodings.Web;
using Microsoft.AspNetCore.Authentication;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web;

namespace Yudao.Framework.Security;

/// <summary>
/// 对应 Java TokenAuthenticationFilter：按令牌查登录用户（不用 JwtBearer）。令牌不存在或过期按匿名处理；
/// 用户类型与端点所需（/admin-api 管理员、/app-api 会员，见 <see cref="RouteMatching.ExpectedUserType"/>）不符时记为拒绝（由守卫返回 403）。
/// challenge、forbid 不走默认的 HTTP 401、403，而是写出 HTTP 200 加 code 401 / 403 与 Java 文案。
/// </summary>
internal sealed class TokenAuthenticationHandler(
    IOptionsMonitor<AuthenticationSchemeOptions> options,
    ILoggerFactory logger,
    UrlEncoder encoder,
    ISecurityBackend backend)
    : AuthenticationHandler<AuthenticationSchemeOptions>(options, logger, encoder)
{
    public const string SchemeName = "YudaoToken";

    protected override async Task<AuthenticateResult> HandleAuthenticateAsync()
    {
        var token = await Context.ObtainAuthorizationAsync().ConfigureAwait(false);
        if (token.Length == 0)
        {
            return AuthenticateResult.NoResult();
        }
        var user = await backend.CheckAccessTokenAsync(token, Context.RequestAborted).ConfigureAwait(false);
        if (user is null)
        {
            // 令牌不存在或过期：免登录接口照常访问，受保护接口由守卫返回 401
            return AuthenticateResult.NoResult();
        }
        var state = RequestSecurityState.Of(Context);
        // 所需用户类型由实际命中的端点决定（路由不区分大小写，不能只看原始路径），见 RouteMatching
        if (RouteMatching.ExpectedUserType(Context) is { } expected && user.UserType != expected)
        {
            state.UserTypeDenied = true;
            return AuthenticateResult.NoResult();
        }
        state.User = user with { VisitTenantId = null };
        var identity = new ClaimsIdentity(
            [new Claim(ClaimTypes.NameIdentifier, user.Id.ToString(CultureInfo.InvariantCulture))], SchemeName);
        return AuthenticateResult.Success(new AuthenticationTicket(new ClaimsPrincipal(identity), SchemeName));
    }

    protected override Task HandleChallengeAsync(AuthenticationProperties properties) =>
        ApiResponses.WriteErrorAsync(Context, GlobalErrorCodes.Unauthorized);

    protected override Task HandleForbiddenAsync(AuthenticationProperties properties) =>
        ApiResponses.WriteErrorAsync(Context, GlobalErrorCodes.Forbidden);
}
