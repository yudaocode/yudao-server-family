using Microsoft.Extensions.Logging;
using Yudao.Framework.Captcha;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Db;
using Yudao.Framework.OperateLog;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Logger;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Sms;
using Yudao.Module.System.Social;
using Yudao.Module.System.User;

namespace Yudao.Module.System.Auth;

/// <summary>
/// 请求方信息，写登录日志与审计字段用。OperatorId 为请求携带的有效登录令牌对应的用户（creator、updater），匿名请求为 null。
/// </summary>
public sealed record AuthClient(string Ip, string UserAgent, long? OperatorId);

/// <summary>
/// 管理端认证，对应 Java AdminAuthService。
/// </summary>
public interface IAuthService
{
    /// <summary>AdminAuthServiceImpl#login：验证码 → 账号密码 → 状态 →（带社交参数时）绑定社交用户 → 记录日志并创建令牌。</summary>
    Task<AuthLoginRespVO> LoginAsync(TenantScope scope, AuthClient client, AuthLoginReqVO req);

    /// <summary>社交授权的跳转地址（SocialClientService#getAuthorizeUrl，管理员类型的社交客户端）。</summary>
    Task<string> GetSocialAuthorizeUrlAsync(TenantScope scope, int socialType, string redirectUri);

    /// <summary>
    /// AdminAuthServiceImpl#socialLogin：授权码换取社交用户 → 绑定的管理员（没有绑定报 1_002_000_005）→ 用户存在 → 状态 → 记录登录日志
    /// （101，账号为用户名）并创建令牌。
    /// </summary>
    Task<AuthLoginRespVO> SocialLoginAsync(TenantScope scope, AuthClient client, AuthSocialLoginReqVO req);

    /// <summary>AdminAuthServiceImpl#refreshToken。</summary>
    Task<AuthLoginRespVO> RefreshTokenAsync(TenantScope scope, AuthClient client, string refreshToken);

    /// <summary>
    /// AdminAuthServiceImpl#logout(token, logType)：令牌不存在时什么都不做；删除成功后记录登出日志（自行登出为 LOGOUT 200，
    /// 管理端删除令牌为 LOGOUT_DELETE 202），不更新最后登录信息。
    /// </summary>
    Task LogoutAsync(TenantScope scope, AuthClient client, string accessToken, long logType);

    /// <summary>AuthController#getPermissionInfo（@DataPermission(enable = false)）。用户不存在时返回 null。</summary>
    Task<AuthPermissionInfoRespVO?> GetPermissionInfoAsync(TenantScope scope, long userId);

    /// <summary>
    /// AdminAuthServiceImpl#sendSmsCode：找回密码场景先做图形验证码校验（关闭验证码时跳过），再校验手机号对应的用户存在，然后发送验证码。
    /// </summary>
    Task SendSmsCodeAsync(TenantScope scope, AuthClient client, AuthSmsSendReqVO req);

    /// <summary>
    /// AdminAuthServiceImpl#smsLogin：使用验证码（不在事务里）→ 按手机号取用户（不存在报 1_002_003_003）→ 记录登录日志（类型 103，账号为
    /// 手机号）并创建令牌。
    /// </summary>
    Task<AuthLoginRespVO> SmsLoginAsync(TenantScope scope, AuthClient client, AuthSmsLoginReqVO req);

    /// <summary>
    /// AdminAuthServiceImpl#resetPassword（@Transactional）：按手机号取用户（不存在报 1_002_003_010）→ 使用验证码 → 更新密码，三步在同一事务；
    /// 改密码失败时验证码不被消费。已有的令牌不吊销（同 Java）。请求带有效令牌时提交后写「重置用户密码」操作日志，匿名时不写。
    /// </summary>
    Task ResetPasswordAsync(TenantScope scope, AuthClient client, OperateLogRequest operation, AuthResetPasswordReqVO req);

    /// <summary>
    /// AdminAuthServiceImpl#register：验证码（不通过报 1_002_000_008，不写登录日志）→ AdminUserServiceImpl#registerUser → 记录登录日志
    /// （100，账号为请求的用户名）并创建令牌。
    /// </summary>
    Task<AuthLoginRespVO> RegisterAsync(TenantScope scope, AuthClient client, AuthRegisterReqVO req);

    /// <summary>AdminAuthQrcodeServiceImpl#createAuthQrcode。</summary>
    Task<AuthQrcodeCreateRespVO> CreateQrcodeAsync(TenantScope scope);

    /// <summary>AdminAuthQrcodeServiceImpl#confirmAuthQrcode：把二维码绑定到登录用户。</summary>
    Task ConfirmQrcodeAsync(TenantScope scope, string qrcodeId, long userId);

    /// <summary>
    /// AdminAuthServiceImpl#qrcodeLogin（@DataPermission(enable = false)）：领取二维码；等待确认时只返回状态。已确认时二维码已被删除，
    /// 用户不存在报 1_002_003_003（不写登录日志），否则记录登录日志（105，账号为用户名）并创建令牌。
    /// </summary>
    Task<AuthQrcodePollRespVO> QrcodeLoginAsync(TenantScope scope, AuthClient client, AuthQrcodePollReqVO req);
}

/// <summary>
/// 验证码配置：yudao.captcha.enable。
/// </summary>
public sealed record CaptchaOptions(bool Enable);

/// <summary>
/// <see cref="IAuthService"/> 的实现。登录流程不在事务里：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。
/// </summary>
internal sealed partial class AuthService(
    AdminUserService users,
    OAuth2TokenService tokens,
    LoginLogService loginLogs,
    PermissionService permissions,
    CaptchaEngine captcha,
    SocialService social,
    CaptchaOptions captchaOptions,
    SmsCodeService smsCodes,
    UserService userService,
    AuthQrcodeService qrcodes,
    DbFactory dbFactory,
    ILogger<AuthService> logger) : IAuthService
{
    /// <summary>免登录接口没有登录用户，数据权限规则不生效。</summary>
    private static readonly DataPermissionScope ResetPasswordIgnore = DataPermissionScope.Ignore("AdminAuthServiceImpl#resetPassword 免登录");

    public async Task SendSmsCodeAsync(TenantScope scope, AuthClient client, AuthSmsSendReqVO req)
    {
        if (req.Scene == SmsScene.AdminMemberResetPassword && captchaOptions.Enable)
        {
            if (string.IsNullOrEmpty(req.CaptchaVerification))
            {
                throw ServiceException.InvalidParam("验证码不能为空");
            }
            var (message, passed) = await captcha.VerificationAsync(req.CaptchaVerification, CancellationToken.None).ConfigureAwait(false);
            if (!passed)
            {
                throw ServiceException.Of(ErrorCodeConstants.AuthRegisterCaptchaCodeError, message);
            }
        }
        _ = await users.GetUserByMobileAsync(null, scope, req.Mobile!).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.AuthMobileNotExists);
        await smsCodes.SendSmsCodeAsync(scope, client.OperatorId, req.Mobile!, req.Scene!.Value, client.Ip).ConfigureAwait(false);
    }

    public async Task<AuthLoginRespVO> SmsLoginAsync(TenantScope scope, AuthClient client, AuthSmsLoginReqVO req)
    {
        await smsCodes.UseSmsCodeAsync(null, scope, client.OperatorId, req.Mobile!, req.Code!, SmsScene.AdminMemberLogin, client.Ip)
            .ConfigureAwait(false);
        var user = await users.GetUserByMobileAsync(null, scope, req.Mobile!).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.UserNotExists);
        return await CreateTokenAfterLoginSuccessAsync(scope, client, user, req.Mobile!, LoginLogType.LoginMobile).ConfigureAwait(false);
    }

    public async Task ResetPasswordAsync(TenantScope scope, AuthClient client, OperateLogRequest operation, AuthResetPasswordReqVO req)
    {
        var record = await dbFactory.InTransactionAsync(async tx =>
        {
            var user = await users.GetUserByMobileAsync(tx, scope, req.Mobile!).ConfigureAwait(false)
                ?? throw ServiceException.Of(ErrorCodeConstants.UserMobileNotExists);
            await smsCodes.UseSmsCodeAsync(tx, scope, client.OperatorId, req.Mobile!, req.Code!, SmsScene.AdminMemberResetPassword, client.Ip)
                .ConfigureAwait(false);
            return await userService.UpdateUserPasswordAsync(tx, scope, ResetPasswordIgnore, operation.UserId, user.Id, req.Password!)
                .ConfigureAwait(false);
        }).ConfigureAwait(false);
        await userService.DispatchOperateLogAsync(scope, operation, record).ConfigureAwait(false);
    }

    public async Task<AuthLoginRespVO> LoginAsync(TenantScope scope, AuthClient client, AuthLoginReqVO req)
    {
        var username = req.Username ?? "";
        await ValidateCaptchaAsync(scope, client, req.CaptchaVerification, username).ConfigureAwait(false);
        var user = await AuthenticateAsync(scope, client, username, req.Password ?? "").ConfigureAwait(false);
        if (req.SocialType is { } socialType)
        {
            // 密码通过后绑定社交用户；可取用同一 code、state 的社交登录留下的接续记录（dotnet/AGENTS.md「社交登录的差异」）
            await social.BindSocialUserAsync(scope, client.OperatorId, user.Id, UserType.Admin, socialType, req.SocialCode!,
                req.SocialState!, SocialBindPurpose.Login).ConfigureAwait(false);
        }
        return await CreateTokenAfterLoginSuccessAsync(scope, client, user, username, LoginLogType.LoginUsername).ConfigureAwait(false);
    }

    public async Task<AuthLoginRespVO> RegisterAsync(TenantScope scope, AuthClient client, AuthRegisterReqVO req)
    {
        if (captchaOptions.Enable)
        {
            if (string.IsNullOrEmpty(req.CaptchaVerification))
            {
                throw ServiceException.InvalidParam("验证码不能为空");
            }
            var (message, passed) = await captcha.VerificationAsync(req.CaptchaVerification, CancellationToken.None).ConfigureAwait(false);
            if (!passed)
            {
                throw ServiceException.Of(ErrorCodeConstants.AuthRegisterCaptchaCodeError, message);
            }
        }
        var user = await userService.RegisterUserAsync(scope, client.OperatorId, req.Username!, req.Nickname!, req.Password!).ConfigureAwait(false);
        return await CreateTokenAfterLoginSuccessAsync(scope, client, user, req.Username!, LoginLogType.LoginUsername).ConfigureAwait(false);
    }

    public Task<AuthQrcodeCreateRespVO> CreateQrcodeAsync(TenantScope scope) => qrcodes.CreateAsync(scope);

    public Task ConfirmQrcodeAsync(TenantScope scope, string qrcodeId, long userId) => qrcodes.ConfirmAsync(scope, qrcodeId, userId);

    public async Task<AuthQrcodePollRespVO> QrcodeLoginAsync(TenantScope scope, AuthClient client, AuthQrcodePollReqVO req)
    {
        var (status, userId) = await qrcodes.PollAsync(scope, req.QrcodeId!, req.Secret!).ConfigureAwait(false);
        if (userId is not { } id)
        {
            return new AuthQrcodePollRespVO { Status = status };
        }
        // 已领取并删除二维码，登录失败或响应丢失时重新扫码
        var user = await users.GetUserAsync(null, scope, id).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.UserNotExists);
        var login = await CreateTokenAfterLoginSuccessAsync(scope, client, user, user.Username, LoginLogType.LoginQrcode).ConfigureAwait(false);
        return new AuthQrcodePollRespVO { Status = status, Login = login };
    }

    public Task<string> GetSocialAuthorizeUrlAsync(TenantScope scope, int socialType, string redirectUri) =>
        social.GetAuthorizeUrlAsync(scope, socialType, UserType.Admin, redirectUri);

    public async Task<AuthLoginRespVO> SocialLoginAsync(TenantScope scope, AuthClient client, AuthSocialLoginReqVO req)
    {
        var userId = await social.GetSocialUserByCodeAsync(scope, UserType.Admin, req.Type!.Value, req.Code!, req.State!)
            .ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.AuthThirdLoginNotBind);
        var user = await users.GetUserAsync(null, scope, userId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.UserNotExists);
        return await CreateTokenAfterLoginSuccessAsync(scope, client, user, user.Username, LoginLogType.LoginSocial).ConfigureAwait(false);
    }

    public async Task<AuthLoginRespVO> RefreshTokenAsync(TenantScope scope, AuthClient client, string refreshToken)
    {
        var created = await tokens.RefreshAccessTokenAsync(scope, refreshToken, OAuth2ClientConstants.ClientIdDefault, client.OperatorId)
            .ConfigureAwait(false);
        return LoginResp(created);
    }

    public async Task LogoutAsync(TenantScope scope, AuthClient client, string accessToken, long logType)
    {
        var removed = await tokens.RemoveAccessTokenAsync(scope, accessToken, client.OperatorId).ConfigureAwait(false);
        if (removed is null)
        {
            return;
        }
        var username = "";
        if (removed.UserType == UserType.Admin)
        {
            var user = await users.GetUserAsync(null, scope, removed.UserId).ConfigureAwait(false);
            username = user?.Username ?? "";
        }
        await CreateLoginLogAsync(scope, client, removed.UserId, removed.UserType, username,
            logType, LoginResult.Success).ConfigureAwait(false);
    }

    public async Task<AuthPermissionInfoRespVO?> GetPermissionInfoAsync(TenantScope scope, long userId)
    {
        var user = await users.GetUserAsync(null, scope, userId).ConfigureAwait(false);
        if (user is null)
        {
            return null;
        }
        var userVO = new AuthPermissionInfoRespVO.UserVO
        {
            Id = user.Id,
            Nickname = user.Nickname,
            Avatar = user.Avatar,
            DeptId = user.DeptId,
            Username = user.Username,
            Email = user.Email,
        };
        var roleIds = await permissions.GetUserRoleIdListByUserIdAsync(scope, userId).ConfigureAwait(false);
        if (roleIds.Count == 0)
        {
            return new AuthPermissionInfoRespVO { User = userVO };
        }
        var roles = PermissionService.EnableRoles(await permissions.GetRoleListAsync(scope, roleIds).ConfigureAwait(false));
        var menuIds = await permissions.GetRoleMenuListByRoleIdAsync(scope, roles).ConfigureAwait(false);
        var menus = PermissionService.FilterDisableMenus(await permissions.GetMenuListAsync(menuIds).ConfigureAwait(false));
        return new AuthPermissionInfoRespVO
        {
            User = userVO,
            // Java convertSet（HashSet，无序）：这里按首次出现顺序去重
            Roles = roles.Select(role => role.Code).Distinct().ToList(),
            Permissions = menus.Select(menu => menu.Permission ?? "").Distinct().ToList(),
            Menus = BuildMenuTree(menus),
        };
    }

    /// <summary>
    /// 开启验证码时先按 CodeEnableGroup 校验非空，再做二次校验；不通过时记 CAPTCHA_CODE_ERROR 日志。
    /// </summary>
    private async Task ValidateCaptchaAsync(TenantScope scope, AuthClient client, string? captchaVerification, string username)
    {
        if (!captchaOptions.Enable)
        {
            return;
        }
        if (string.IsNullOrEmpty(captchaVerification))
        {
            throw ServiceException.InvalidParam("验证码不能为空");
        }
        var (message, passed) = await captcha.VerificationAsync(captchaVerification, CancellationToken.None).ConfigureAwait(false);
        if (passed)
        {
            return;
        }
        await CreateLoginLogAsync(scope, client, null, UserType.Admin, username,
            LoginLogType.LoginUsername, LoginResult.CaptchaCodeError).ConfigureAwait(false);
        throw ServiceException.Of(ErrorCodeConstants.AuthLoginCaptchaCodeError, message);
    }

    /// <summary>AdminAuthServiceImpl#authenticate：失败时记登录日志。OAuth2 密码模式没有带 password 时按系统异常（同 Java BCrypt 对 null 的处理）。</summary>
    internal async Task<AdminUserDO> AuthenticateAsync(TenantScope scope, AuthClient client, string username, string? password)
    {
        var user = await users.GetUserByUsernameAsync(scope, username).ConfigureAwait(false);
        if (user is null)
        {
            await CreateLoginLogAsync(scope, client, null, UserType.Admin, username,
                LoginLogType.LoginUsername, LoginResult.BadCredentials).ConfigureAwait(false);
            throw ServiceException.Of(ErrorCodeConstants.AuthLoginBadCredentials);
        }
        if (!AdminUserService.IsPasswordMatch(password ?? throw new InvalidOperationException("密码模式缺少 password"), user.Password))
        {
            await CreateLoginLogAsync(scope, client, user.Id, UserType.Admin, username,
                LoginLogType.LoginUsername, LoginResult.BadCredentials).ConfigureAwait(false);
            throw ServiceException.Of(ErrorCodeConstants.AuthLoginBadCredentials);
        }
        await ValidateUserStatusAsync(scope, client, user, username, LoginLogType.LoginUsername).ConfigureAwait(false);
        return user;
    }

    private async Task ValidateUserStatusAsync(TenantScope scope, AuthClient client, AdminUserDO user, string username, long logType)
    {
        if (user.Status != CommonStatus.Disable)
        {
            return;
        }
        await CreateLoginLogAsync(scope, client, user.Id, UserType.Admin, username, logType,
            LoginResult.UserDisabled).ConfigureAwait(false);
        throw ServiceException.Of(ErrorCodeConstants.AuthLoginUserDisabled);
    }

    private async Task<AuthLoginRespVO> CreateTokenAfterLoginSuccessAsync(TenantScope scope, AuthClient client, AdminUserDO user, string username, long logType)
    {
        await ValidateUserStatusAsync(scope, client, user, username, logType).ConfigureAwait(false);
        await CreateLoginLogAsync(scope, client, user.Id, UserType.Admin, username, logType,
            LoginResult.Success).ConfigureAwait(false);
        var created = await tokens.CreateAccessTokenAsync(scope, user.Id, UserType.Admin,
            OAuth2ClientConstants.ClientIdDefault, client.OperatorId).ConfigureAwait(false);
        return LoginResp(created);
    }

    /// <summary>
    /// 写登录日志；登录成功时同时更新用户的最后登录 IP 与时间（AdminAuthServiceImpl#createLoginLog），登出（createLogoutLog）不更新。
    /// </summary>
    private async Task CreateLoginLogAsync(TenantScope scope, AuthClient client, long? userId, int userType, string username, long logType, int result)
    {
        await loginLogs.CreateLoginLogAsync(scope, new LoginLogCreateReq(
            logType, userId, userType, username, result, client.Ip, client.UserAgent, client.OperatorId)).ConfigureAwait(false);
        if (userId is { } id && result == LoginResult.Success
            && logType is not (LoginLogType.LogoutSelf or LoginLogType.LogoutDelete))
        {
            await users.UpdateUserLoginAsync(scope, id, client.Ip, client.OperatorId).ConfigureAwait(false);
        }
    }

    private static AuthLoginRespVO LoginResp(OAuth2AccessTokenDO created) => new()
    {
        UserId = created.UserId,
        AccessToken = created.AccessToken,
        RefreshToken = created.RefreshToken,
        ExpiresTime = created.ExpiresTime,
    };

    /// <summary>
    /// AuthConvert#buildMenuTree：去掉按钮，按 sort 稳定排序，挂到父节点下；找不到父节点的丢弃。
    /// </summary>
    private List<AuthPermissionInfoRespVO.MenuVO> BuildMenuTree(List<MenuDO> menus)
    {
        var sorted = menus.Where(menu => menu.Type != MenuType.Button).OrderBy(menu => menu.Sort).ToList();
        var ids = sorted.Select(menu => menu.Id).ToHashSet();
        foreach (var menu in sorted)
        {
            if (menu.ParentId != MenuDO.IdRoot && !ids.Contains(menu.ParentId))
            {
                LogParentNotFound(logger, menu.Id, menu.ParentId);
            }
        }
        List<AuthPermissionInfoRespVO.MenuVO>? ChildrenOf(long parent, int depth)
        {
            List<AuthPermissionInfoRespVO.MenuVO>? result = null;
            foreach (var menu in sorted)
            {
                if (menu.ParentId != parent || menu.Id == parent)
                {
                    continue;
                }
                var node = new AuthPermissionInfoRespVO.MenuVO
                {
                    Id = menu.Id,
                    ParentId = menu.ParentId,
                    Name = menu.Name,
                    Path = menu.Path,
                    Component = menu.Component,
                    ComponentName = menu.ComponentName,
                    Icon = menu.Icon,
                    // 三列在库里非空（bit(1) NOT NULL）
                    Visible = menu.Visible.GetValueOrDefault(),
                    KeepAlive = menu.KeepAlive.GetValueOrDefault(),
                    AlwaysShow = menu.AlwaysShow.GetValueOrDefault(),
                };
                if (depth < sorted.Count)
                {
                    node.Children = ChildrenOf(menu.Id, depth + 1);
                }
                (result ??= []).Add(node);
            }
            return result;
        }
        return ChildrenOf(MenuDO.IdRoot, 0) ?? [];
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "[buildRouterTree] 找不到父资源 id={Id} parentId={ParentId}")]
    private static partial void LogParentNotFound(ILogger logger, long id, long parentId);
}
