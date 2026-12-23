using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.OAuth2;

/// <summary>调用方的客户端编号与密钥。</summary>
public sealed record OAuth2ClientCredential(string ClientId, string ClientSecret)
{
    /// <summary>不带密钥，避免对象被写进日志时泄露。</summary>
    public override string ToString() => $"OAuth2ClientCredential {{ ClientId = {ClientId} }}";
}

/// <summary>token 接口的请求参数，除 GrantType 外都可空。</summary>
public sealed record OAuth2TokenRequest(string GrantType, string? Code, string? RedirectUri, string? State, string? Username, string? Password,
    string? Scope, string? RefreshToken)
{
    /// <summary>不带密码、授权码与刷新令牌。</summary>
    public override string ToString() => $"OAuth2TokenRequest {{ GrantType = {GrantType} }}";
}

/// <summary>申请授权的请求参数，Scope 是 <c>{"scope 名": true/false}</c> 的 JSON 文本。</summary>
public sealed record OAuth2AuthorizeRequest(string ResponseType, string ClientId, string? Scope, string RedirectUri, bool AutoApprove, string? State);

/// <summary>OAuth2.0 开放接口（Java OAuth2OpenController 的方法体、OAuth2GrantService、OAuth2ApproveService、OAuth2CodeService）。</summary>
public interface IOAuth2OpenService
{
    /// <summary>先校验授权类型，再校验客户端（密钥、授权类型、scope、回调地址），最后按授权类型签发令牌。</summary>
    Task<OAuth2OpenAccessTokenRespVO> PostAccessTokenAsync(TenantScope scope, AuthClient client, OAuth2ClientCredential credential, OAuth2TokenRequest request);

    /// <summary>删除该客户端的访问令牌；令牌不存在、属于其它客户端或其它租户时返回 false。</summary>
    Task<bool> RevokeTokenAsync(TenantScope scope, long? operatorId, OAuth2ClientCredential credential, string token);

    /// <summary>校验访问令牌，不存在或已过期报 401。</summary>
    Task<OAuth2OpenCheckTokenRespVO> CheckTokenAsync(OAuth2ClientCredential credential, string token);

    /// <summary>授权页信息：客户端名称、图标与用户已批准的 scope。</summary>
    Task<OAuth2OpenAuthorizeInfoRespVO> GetAuthorizeInfoAsync(TenantScope scope, long userId, string clientId);

    /// <summary>批准或拒绝授权，返回重定向地址；自动授权不通过时返回 null。</summary>
    Task<string?> ApproveOrDenyAsync(TenantScope scope, long userId, OAuth2AuthorizeRequest request);
}

/// <summary>
/// <see cref="IOAuth2OpenService"/> 的实现。授权码与批准记录都带租户：OAuth2CodeDO、OAuth2ApproveDO 没有 @TenantIgnore，
/// TenantDatabaseInterceptor 对它们照样加租户条件。
/// </summary>
internal sealed class OAuth2OpenService(
    DbFactory dbFactory,
    OAuth2ClientService clients,
    OAuth2TokenService tokens,
    AuthService auth,
    AppClock clock) : IOAuth2OpenService
{
    /// <summary>授权码的有效期（OAuth2CodeServiceImpl.TIMEOUT）。</summary>
    private static readonly TimeSpan CodeTimeout = TimeSpan.FromMinutes(5);

    /// <summary>批准记录的有效期（OAuth2ApproveServiceImpl.TIMEOUT）。</summary>
    private static readonly TimeSpan ApproveTimeout = TimeSpan.FromDays(30);

    private static ServiceException BadRequest(string message) => new(GlobalErrorCodes.BadRequest.Code, message);

    private static ServiceException Unauthorized(string message) => new(GlobalErrorCodes.Unauthorized.Code, message);

    public async Task<OAuth2OpenAccessTokenRespVO> PostAccessTokenAsync(TenantScope scope, AuthClient client, OAuth2ClientCredential credential,
        OAuth2TokenRequest request)
    {
        var scopes = OAuth2Utils.BuildScopes(request.Scope);
        switch (request.GrantType)
        {
            case OAuth2GrantType.AuthorizationCode or OAuth2GrantType.Password or OAuth2GrantType.ClientCredentials or OAuth2GrantType.RefreshToken:
                break;
            case OAuth2GrantType.Implicit:
                throw BadRequest("Token 接口不支持 implicit 授权模式");
            default:
                throw BadRequest($"未知授权类型({request.GrantType})");
        }
        var valid = await clients.ValidOAuthClientAsync(credential.ClientId, credential.ClientSecret, request.GrantType, scopes, request.RedirectUri)
            .ConfigureAwait(false);
        var clientId = valid.ClientId;
        var scopesJson = JacksonStringList.Encode(scopes);
        var token = request.GrantType switch
        {
            OAuth2GrantType.AuthorizationCode => await GrantAuthorizationCodeAsync(scope, client.OperatorId, clientId, request).ConfigureAwait(false),
            OAuth2GrantType.Password => await tokens.CreateAccessTokenAsync(scope,
                (await auth.AuthenticateAsync(scope, client, request.Username ?? "", request.Password).ConfigureAwait(false)).Id,
                UserType.Admin, clientId, client.OperatorId, scopesJson).ConfigureAwait(false),
            OAuth2GrantType.ClientCredentials => await tokens.CreateAccessTokenAsync(scope, OAuth2TokenService.ClientUserId, UserType.Admin, clientId,
                client.OperatorId, scopesJson).ConfigureAwait(false),
            _ => await tokens.RefreshAccessTokenAsync(scope, request.RefreshToken ?? "", clientId, client.OperatorId).ConfigureAwait(false),
        };
        return new OAuth2OpenAccessTokenRespVO
        {
            AccessToken = token.AccessToken,
            RefreshToken = token.RefreshToken,
            TokenType = OAuth2Utils.TokenTypeBearer,
            ExpiresIn = OAuth2Utils.GetExpiresIn(token.ExpiresTime, clock.Now()),
            Scope = OAuth2Utils.BuildScopeStr(JacksonStringList.Decode(token.Scopes, "访问令牌的 scopes")),
        };
    }

    /// <summary>OAuth2GrantServiceImpl#grantAuthorizationCodeForAccessToken：授权码先消费再核对，核对不通过也不能再用。</summary>
    private async Task<OAuth2AccessTokenDO> GrantAuthorizationCodeAsync(TenantScope scope, long? operatorId, string clientId, OAuth2TokenRequest request)
    {
        var code = await ConsumeCodeAsync(scope, operatorId, request.Code).ConfigureAwait(false);
        if (clientId != code.ClientId)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2GrantClientIdMismatch);
        }
        if (request.RedirectUri != code.RedirectUri)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2GrantRedirectUriMismatch);
        }
        // state 列的默认值是空串，请求没有 state 时按空串比较
        if ((request.State ?? "") != code.State)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2GrantStateMismatch);
        }
        return await tokens.CreateAccessTokenAsync(scope, code.UserId, code.UserType, code.ClientId, operatorId, code.Scopes).ConfigureAwait(false);
    }

    /// <summary>
    /// OAuth2CodeServiceImpl#consumeAuthorizationCode：不存在或已过期时报错，否则逻辑删除并返回，不看删除行数。
    /// </summary>
    private async Task<OAuth2CodeDO> ConsumeCodeAsync(TenantScope scope, long? operatorId, string? code)
    {
        var db = dbFactory.Create();
        var found = code is null
            ? null
            : await db.TenantQueryable<OAuth2CodeDO>(scope).Where(it => it.Code == code).OrderBy(it => it.Id).SelectOneAsync("OAuth2 授权码")
                .ConfigureAwait(false);
        if (found is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2CodeNotExists);
        }
        if (clock.IsExpired(found.ExpiresTime))
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2CodeExpire);
        }
        var id = found.Id;
        await db.TenantUpdateable<OAuth2CodeDO>(scope).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
        return found;
    }

    public async Task<bool> RevokeTokenAsync(TenantScope scope, long? operatorId, OAuth2ClientCredential credential, string token)
    {
        var client = await clients.ValidOAuthClientAsync(credential.ClientId, credential.ClientSecret).ConfigureAwait(false);
        var found = await tokens.GetAccessTokenAsync(token).ConfigureAwait(false);
        return found is not null && found.ClientId == client.ClientId
            && await tokens.RemoveAccessTokenAsync(scope, token, operatorId).ConfigureAwait(false) is not null;
    }

    public async Task<OAuth2OpenCheckTokenRespVO> CheckTokenAsync(OAuth2ClientCredential credential, string token)
    {
        await clients.ValidOAuthClientAsync(credential.ClientId, credential.ClientSecret).ConfigureAwait(false);
        var found = await tokens.GetAccessTokenAsync(token).ConfigureAwait(false) ?? throw Unauthorized("访问令牌不存在");
        if (clock.IsExpired(found.ExpiresTime))
        {
            throw Unauthorized("访问令牌已过期");
        }
        return new OAuth2OpenCheckTokenRespVO
        {
            UserId = found.UserId,
            // Java OAuth2OpenConvert#convert2 固定返回管理员
            UserType = UserType.Admin,
            TenantId = found.TenantId,
            ClientId = found.ClientId,
            Scopes = JacksonStringList.Decode(found.Scopes, "访问令牌的 scopes"),
            AccessToken = found.AccessToken,
            Exp = clock.ToEpochMilli(found.ExpiresTime) / 1000,
        };
    }

    public async Task<OAuth2OpenAuthorizeInfoRespVO> GetAuthorizeInfoAsync(TenantScope scope, long userId, string clientId)
    {
        var client = await clients.ValidOAuthClientAsync(clientId).ConfigureAwait(false);
        var approves = await GetApprovesAsync(dbFactory.Create(), scope, userId, clientId).ConfigureAwait(false);
        var scopes = JacksonStringList.Decode(client.Scopes, "OAuth2 客户端的 scopes") ?? throw new InvalidOperationException("OAuth2 客户端没有配置 scopes");
        return new OAuth2OpenAuthorizeInfoRespVO
        {
            Client = new OAuth2OpenClientRespVO(client.Name, client.Logo),
            // 同一 scope 有多条批准记录时取第一条（CollectionUtils#convertMap）
            Scopes = scopes.Select(item => new OAuth2ScopeRespVO(item, approves.Find(approve => approve.Scope == item)?.Approved ?? false)).ToList(),
        };
    }

    public async Task<string?> ApproveOrDenyAsync(TenantScope scope, long userId, OAuth2AuthorizeRequest request)
    {
        var requested = OAuth2Utils.ParseJsonMap(request.Scope);
        IReadOnlyList<string> keys = requested?.Keys ?? [];
        var grantType = request.ResponseType switch
        {
            "code" => OAuth2GrantType.AuthorizationCode,
            "token" => OAuth2GrantType.Implicit,
            _ => throw BadRequest("response_type 参数值只允许 code 和 token"),
        };
        var client = await clients.ValidOAuthClientAsync(request.ClientId, null, grantType, keys, request.RedirectUri).ConfigureAwait(false);
        if (request.AutoApprove)
        {
            if (!await CheckForPreApprovalAsync(scope, userId, client, keys).ConfigureAwait(false))
            {
                return null;
            }
        }
        else if (!await UpdateAfterApprovalAsync(scope, userId, request.ClientId, requested).ConfigureAwait(false))
        {
            return OAuth2Utils.BuildUnsuccessfulRedirect(request.RedirectUri, request.ResponseType, request.State, "access_denied", "User denied access");
        }
        // 只授予值为 true 的 scope
        var approved = keys.Where((_, index) => Approved(requested!.Items[index])).ToList();
        if (grantType == OAuth2GrantType.AuthorizationCode)
        {
            var code = await CreateCodeAsync(scope, userId, client.ClientId, approved, request).ConfigureAwait(false);
            return OAuth2Utils.BuildAuthorizationCodeRedirectUri(request.RedirectUri, code, request.State);
        }
        var token = await tokens.CreateAccessTokenAsync(scope, userId, UserType.Admin, client.ClientId, userId, JacksonStringList.Encode(approved))
            .ConfigureAwait(false);
        return OAuth2Utils.BuildImplicitRedirectUri(request.RedirectUri, token.AccessToken, request.State,
            OAuth2Utils.GetExpiresIn(token.ExpiresTime, clock.Now()), approved, OAuth2Utils.ParseJsonMap(client.AdditionalInformation));
    }

    /// <summary>Map 的值不是布尔时 Java 拆箱抛异常，按系统异常。</summary>
    private static bool Approved(JsonValue value) => value.Bool ?? throw new InvalidOperationException("scope 的值不是布尔");

    private async Task<string> CreateCodeAsync(TenantScope scope, long userId, string clientId, List<string> scopes, OAuth2AuthorizeRequest request)
    {
        var now = clock.Now();
        var row = new OAuth2CodeDO
        {
            Code = OAuth2TokenService.GenerateToken(),
            UserId = userId,
            UserType = UserType.Admin,
            ClientId = clientId,
            Scopes = JacksonStringList.Encode(scopes),
            ExpiresTime = now + CodeTimeout,
            RedirectUri = request.RedirectUri,
            State = request.State,
            TenantId = scope.InsertId,
        };
        await dbFactory.Create().InsertAsync(row, now, userId).ConfigureAwait(false);
        return row.Code;
    }

    /// <summary>
    /// OAuth2ApproveServiceImpl#checkForPreApproval：请求的 scope 都在客户端的自动授权里时逐个记为已批准；否则看用户已批准且未过期的是否包含全部。
    /// </summary>
    private Task<bool> CheckForPreApprovalAsync(TenantScope scope, long userId, OAuth2ClientDO client, IReadOnlyList<string> requested) =>
        dbFactory.InTransactionAsync(async tx =>
        {
            if (OAuth2Utils.ContainsAll(JacksonStringList.Decode(client.AutoApproveScopes, "OAuth2 客户端的 auto_approve_scopes"), requested))
            {
                var expires = clock.Now() + ApproveTimeout;
                foreach (var item in requested)
                {
                    await SaveApproveAsync(tx, scope, userId, client.ClientId, item, true, expires).ConfigureAwait(false);
                }
                return true;
            }
            var approves = await GetApprovesAsync(tx, scope, userId, client.ClientId).ConfigureAwait(false);
            return OAuth2Utils.ContainsAll(approves.Where(item => item.Approved).Select(item => item.Scope).ToList(), requested);
        });

    /// <summary>OAuth2ApproveServiceImpl#updateAfterApproval：没有请求 scope 时通过；否则逐个保存结果，至少同意一个才通过。</summary>
    private async Task<bool> UpdateAfterApprovalAsync(TenantScope scope, long userId, string clientId, JsonValue? requested)
    {
        if (requested is null || requested.Keys.Count == 0)
        {
            return true;
        }
        return await dbFactory.InTransactionAsync(async tx =>
        {
            var success = false;
            var expires = clock.Now() + ApproveTimeout;
            for (var i = 0; i < requested.Keys.Count; i++)
            {
                var approved = Approved(requested.Items[i]);
                success |= approved;
                await SaveApproveAsync(tx, scope, userId, clientId, requested.Keys[i], approved, expires).ConfigureAwait(false);
            }
            return success;
        }).ConfigureAwait(false);
    }

    private async Task<List<OAuth2ApproveDO>> GetApprovesAsync(ISqlSugarClient db, TenantScope scope, long userId, string clientId)
    {
        var userType = UserType.Admin;
        var rows = await db.TenantQueryable<OAuth2ApproveDO>(scope).Where(it => it.UserId == userId && it.UserType == userType && it.ClientId == clientId)
            .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        rows.RemoveAll(row => clock.IsExpired(row.ExpiresTime));
        return rows;
    }

    /// <summary>OAuth2ApproveServiceImpl#saveApprove：先更新，没有更新到恰好一行时插入。</summary>
    private async Task SaveApproveAsync(ISqlSugarClient tx, TenantScope scope, long userId, string clientId, string item, bool approved, DateTime expires)
    {
        var (now, userType) = (clock.Now(), UserType.Admin);
        var updated = await tx.TenantUpdateable<OAuth2ApproveDO>(scope)
            .SetColumns(it => it.Approved == approved)
            .SetColumns(it => it.ExpiresTime == expires)
            .UpdateFill(now, userId)
            .Where(it => it.UserId == userId && it.UserType == userType && it.ClientId == clientId && it.Scope == item)
            .ExecuteCommandAsync().ConfigureAwait(false);
        if (updated == 1)
        {
            return;
        }
        await tx.InsertAsync(new OAuth2ApproveDO
        {
            UserId = userId,
            UserType = userType,
            ClientId = clientId,
            Scope = item,
            Approved = approved,
            ExpiresTime = expires,
            TenantId = scope.InsertId,
        }, now, userId).ConfigureAwait(false);
    }
}
