using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Extensions.Logging;
using SqlSugar;
using StackExchange.Redis;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Redis;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.User;
using JsonValue = System.Text.Json.Nodes.JsonValue;

namespace Yudao.Module.System.OAuth2;

/// <summary>
/// 访问令牌与刷新令牌，对应 Java OAuth2TokenServiceImpl、OAuth2AccessTokenMapper、OAuth2RefreshTokenMapper、OAuth2AccessTokenRedisDAO。
/// <para>令牌校验以数据库为准（每次查库）；Redis 的 <c>oauth2_access_token:{token}</c> 只按 Java 格式写入和删除，供同库运行的 Java 实例读取。</para>
/// <para>租户语义（同 rust/AGENTS.md 第 9 节）：按令牌值识别是全局查询；刷新、登出只在令牌所属租户与请求租户一致时进行；
/// 锁序统一为「用户行 → 刷新令牌行 → 访问令牌行」；提交后的 Redis 写入、删除失败只记日志。</para>
/// </summary>
internal sealed partial class OAuth2TokenService(
    DbFactory dbFactory,
    OAuth2TokenRepository repository,
    OAuth2ClientService clients,
    AdminUserService users,
    IConnectionMultiplexer redis,
    AppClock clock,
    JsonSerializerOptions wireOptions,
    ILogger<OAuth2TokenService> logger)
{
    /// <summary>客户端模式（client_credentials）的令牌没有对应用户，用户编号为 0（OAuth2GrantServiceImpl#grantClientCredentials）。</summary>
    internal const long ClientUserId = 0;

    private const string RedisKeyPrefix = "oauth2_access_token:";

    private static ServiceException InvalidRefreshToken => new(GlobalErrorCodes.BadRequest.Code, "无效的刷新令牌");
    private static ServiceException RefreshClientMismatch => new(GlobalErrorCodes.BadRequest.Code, "刷新令牌的客户端编号不正确");
    private static ServiceException RefreshExpired => new(GlobalErrorCodes.Unauthorized.Code, "刷新令牌已过期");

    /// <summary>
    /// IdUtil.fastSimpleUUID()：随机 UUID 去掉横线，32 位小写十六进制。
    /// </summary>
    internal static string GenerateToken() => Guid.NewGuid().ToString("N");

    /// <summary>
    /// OAuth2TokenServiceImpl#createAccessToken：同一事务内先插入刷新令牌再插入访问令牌，提交后写 Redis。
    /// 事务内锁住用户行复核状态，与并发的禁用、删除串行；此时用户已被禁用则返回「登录失败，账号被禁用」。
    /// operatorId 为本次请求带的有效令牌对应的用户，写入两条令牌的 creator、updater；匿名请求为 null。
    /// scopes 为授权范围的 JSON 数组文本，登录签发的令牌没有授权范围，传 null。
    /// </summary>
    public async Task<OAuth2AccessTokenDO> CreateAccessTokenAsync(TenantScope scope, long userId, int userType, string clientId, long? operatorId,
        string? scopes = null)
    {
        var client = await clients.ValidOAuthClientAsync(clientId).ConfigureAwait(false);
        var tenantId = scope.InsertId;
        var created = await dbFactory.InTransactionAsync(async tx =>
        {
            if (!await LockActiveUserAsync(tx, scope, userId, userType).ConfigureAwait(false))
            {
                throw ServiceException.Of(ErrorCodeConstants.AuthLoginUserDisabled);
            }
            var now = clock.Now();
            var refresh = new OAuth2RefreshTokenDO
            {
                UserId = userId,
                RefreshToken = GenerateToken(),
                UserType = userType,
                ClientId = client.ClientId,
                Scopes = scopes,
                ExpiresTime = now.AddSeconds(client.RefreshTokenValiditySeconds),
                TenantId = tenantId,
            };
            // 匿名签发的令牌 creator、updater 写 SQL NULL（Java 9be291b8 双库实跑，e2e test_token_audit_fields）
            refresh.Id = await tx.InsertWithNullAuditAsync(refresh, now, operatorId).ConfigureAwait(false);
            return await InsertAccessTokenAsync(tx, refresh, client, operatorId).ConfigureAwait(false);
        }).ConfigureAwait(false);
        await CacheAccessTokenAsync(created).ConfigureAwait(false);
        return created;
    }

    /// <summary>
    /// OAuth2TokenServiceImpl#refreshAccessToken：不轮换刷新令牌、不删旧访问令牌；过期时删除该组令牌并返回 401。
    /// 只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE 返回系统异常；家族统一返回「无效的刷新令牌」）。
    /// 签发在事务里锁住用户行与刷新令牌行：刷新令牌已被吊销、用户已停用或删除时同样返回「无效的刷新令牌」。
    /// </summary>
    public async Task<OAuth2AccessTokenDO> RefreshAccessTokenAsync(TenantScope scope, string refreshToken, string clientId, long? operatorId)
    {
        var found = await repository.SelectRefreshTokenAsync(dbFactory.Create(), GlobalLookup, refreshToken).ConfigureAwait(false)
            ?? throw InvalidRefreshToken;
        if (Owned(scope, found.TenantId) is not { } ownedScope)
        {
            LogRefreshTenantMismatch(logger, found.TenantId, scope.ToString());
            throw InvalidRefreshToken;
        }
        var client = await clients.ValidOAuthClientAsync(clientId).ConfigureAwait(false);
        if (clientId != found.ClientId)
        {
            throw RefreshClientMismatch;
        }
        var (created, removed) = await dbFactory.InTransactionAsync<(OAuth2AccessTokenDO?, List<string>)>(async tx =>
        {
            // 锁顺序与吊销一致：先用户行，再刷新令牌；过期与用户状态都按锁住后的当前行判断
            var active = await LockActiveUserAsync(tx, ownedScope, found.UserId, found.UserType).ConfigureAwait(false);
            var locked = await repository.SelectRefreshTokenForUpdateAsync(tx, ownedScope, refreshToken).ConfigureAwait(false)
                ?? throw InvalidRefreshToken;
            if (clock.IsExpired(locked.ExpiresTime))
            {
                // Java 先判过期：删除该组令牌并提交，再返回 401（与用户是否停用无关）。两处都是 deleteById，
                // 填充 update_time 与 updater（匿名刷新为 NULL，带有效访问令牌时为其用户）
                var tokens = await RemoveAccessTokensByRefreshTokenAsync(tx, ownedScope, refreshToken, null, operatorId).ConfigureAwait(false);
                if (await repository.DeleteRefreshTokenByIdAsync(tx, ownedScope, locked.Id, clock.Now(), operatorId).ConfigureAwait(false))
                {
                    tokens.Add(refreshToken);
                }
                return (null, tokens);
            }
            if (!active)
            {
                throw InvalidRefreshToken;
            }
            return (await InsertAccessTokenAsync(tx, locked, client, operatorId).ConfigureAwait(false), []);
        }).ConfigureAwait(false);
        if (created is null)
        {
            await UncacheAsync(removed).ConfigureAwait(false);
            throw RefreshExpired;
        }
        await CacheAccessTokenAsync(created).ConfigureAwait(false);
        return created;
    }

    /// <summary>
    /// OAuth2TokenServiceImpl#checkAccessToken：全局识别；访问令牌查不到时再按刷新令牌查（Java getAccessToken，
    /// WebSocket 等只能带一个令牌的场景）。令牌不存在或过期时返回 null。
    /// </summary>
    public async Task<LoginUser?> CheckAccessTokenAsync(string token)
    {
        var found = await GetAccessTokenAsync(token).ConfigureAwait(false);
        return found is null || clock.IsExpired(found.ExpiresTime) ? null : LoginUserOf(found);
    }

    /// <summary>OAuth2TokenServiceImpl#getAccessToken：全局识别，不判断访问令牌是否过期；未过期的刷新令牌按访问令牌的形式返回。</summary>
    internal async Task<OAuth2AccessTokenDO?> GetAccessTokenAsync(string token)
    {
        var db = dbFactory.Create();
        var found = await repository.SelectAccessTokenAsync(db, GlobalLookup, token).ConfigureAwait(false);
        if (found is null)
        {
            var refresh = await repository.SelectRefreshTokenAsync(db, GlobalLookup, token).ConfigureAwait(false);
            if (refresh is not null && !clock.IsExpired(refresh.ExpiresTime))
            {
                found = new OAuth2AccessTokenDO
                {
                    Id = refresh.Id,
                    UserId = refresh.UserId,
                    UserType = refresh.UserType,
                    UserInfo = await BuildUserInfoAsync(db, refresh.TenantId, refresh.UserId, refresh.UserType).ConfigureAwait(false),
                    AccessToken = refresh.RefreshToken,
                    RefreshToken = refresh.RefreshToken,
                    ClientId = refresh.ClientId,
                    Scopes = refresh.Scopes,
                    ExpiresTime = refresh.ExpiresTime,
                    TenantId = refresh.TenantId,
                };
            }
        }
        return found;
    }

    /// <summary>
    /// OAuth2TokenServiceImpl#removeAccessToken：删除同一刷新令牌下的全部访问令牌和刷新令牌。
    /// 只处理属于请求租户的令牌；令牌不存在、不属于请求租户或已被并发删除时返回 null，调用方不记登出日志、不清缓存。
    /// 访问令牌按 deleteById 填充（updater 为本次请求的登录用户 operatorId），刷新令牌按 deleteByRefreshToken 不填充。
    /// </summary>
    public async Task<OAuth2AccessTokenDO?> RemoveAccessTokenAsync(TenantScope scope, string accessToken, long? operatorId)
    {
        var found = await repository.SelectAccessTokenAsync(dbFactory.Create(), GlobalLookup, accessToken).ConfigureAwait(false);
        if (found is null)
        {
            return null;
        }
        if (Owned(scope, found.TenantId) is not { } ownedScope)
        {
            LogLogoutTenantMismatch(logger, found.TenantId, scope.ToString());
            return null;
        }
        var removed = await dbFactory.InTransactionAsync(async tx =>
        {
            var tokens = await RemoveAccessTokensByRefreshTokenAsync(tx, ownedScope, found.RefreshToken, found, operatorId).ConfigureAwait(false);
            var refreshDeleted = await repository.DeleteRefreshTokenAsync(tx, ownedScope, found.RefreshToken).ConfigureAwait(false);
            if (tokens.Count == 0 && !refreshDeleted)
            {
                // 本次没有删除任何行：空事务提交即可，调用方按令牌不存在处理
                return null;
            }
            tokens.Add(found.RefreshToken);
            return tokens;
        }).ConfigureAwait(false);
        if (removed is null)
        {
            return null;
        }
        await UncacheAsync(removed).ConfigureAwait(false);
        return found;
    }

    /// <summary>
    /// OAuth2TokenServiceImpl#removeAdminUserTokens（Propagation.MANDATORY）：在调用方事务里按租户删除这些管理员的授权码、访问令牌（按主键
    /// 升序逐个删）与刷新令牌，每批 500 个用户；返回提交后要清理缓存的令牌值（访问令牌、它的刷新令牌、刷新令牌，去重）。
    /// 调用方在 READ COMMITTED 事务里已经写了用户行（持有写锁），并发签发在锁用户行时等待并看到新状态。锁序与登出、刷新一致：
    /// 用户行 → 刷新令牌行（按主键加锁，避免无索引的用户条件扩大锁范围）→ 访问令牌行；Java 先删访问令牌再删刷新令牌，
    /// 这里先锁刷新令牌，删除结果不变。删除都按 deleteById/deleteByIds 补 updater、update_time。
    /// </summary>
    internal async Task<List<string>> RemoveAdminUserTokensAsync(ISqlSugarClient tx, TenantScope scope, IEnumerable<long> userIds, long? operatorId)
    {
        const int batchSize = 500;
        var ids = userIds.Distinct().ToList();
        var tokens = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        void Add(string value)
        {
            if (seen.Add(value))
            {
                tokens.Add(value);
            }
        }
        var userType = UserType.Admin;
        var now = clock.Now();
        foreach (var batch in ids.Chunk(batchSize))
        {
            var codeIds = await tx.TenantQueryable<OAuth2CodeDO>(scope).Where(it => batch.Contains(it.UserId) && it.UserType == userType)
                .OrderBy(it => it.Id).Select(it => it.Id).ToListAsync().ConfigureAwait(false);
            if (codeIds.Count > 0)
            {
                await tx.TenantUpdateable<OAuth2CodeDO>(scope).Where(it => codeIds.Contains(it.Id)).MarkDeletedAsync(now, operatorId)
                    .ConfigureAwait(false);
            }
            var refreshIds = await tx.TenantQueryable<OAuth2RefreshTokenDO>(scope)
                .Where(it => batch.Contains(it.UserId) && it.UserType == userType).OrderBy(it => it.Id).Select(it => it.Id).ToListAsync()
                .ConfigureAwait(false);
            // 加锁读取拿到最新已提交版本，被并发登出删掉的行就此排除
            List<OAuth2RefreshTokenDO> refreshTokens = refreshIds.Count == 0
                ? []
                : await tx.TenantQueryable<OAuth2RefreshTokenDO>(scope).Where(it => refreshIds.Contains(it.Id)).OrderBy(it => it.Id)
                    .ToListForUpdateAsync(tx).ConfigureAwait(false);
            var accessTokens = await tx.TenantQueryable<OAuth2AccessTokenDO>(scope)
                .Where(it => batch.Contains(it.UserId) && it.UserType == userType).OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
            foreach (var access in accessTokens)
            {
                var accessId = access.Id;
                await tx.TenantUpdateable<OAuth2AccessTokenDO>(scope).Where(it => it.Id == accessId).MarkDeletedAsync(now, operatorId)
                    .ConfigureAwait(false);
            }
            if (refreshTokens.Count > 0)
            {
                var lockedIds = refreshTokens.Select(it => it.Id).ToList();
                await tx.TenantUpdateable<OAuth2RefreshTokenDO>(scope).Where(it => lockedIds.Contains(it.Id)).MarkDeletedAsync(now, operatorId)
                    .ConfigureAwait(false);
            }
            accessTokens.ForEach(it => Add(it.AccessToken));
            accessTokens.ForEach(it => Add(it.RefreshToken));
            refreshTokens.ForEach(it => Add(it.RefreshToken));
        }
        return tokens;
    }

    /// <summary>removeAdminUserTokens 注册的提交后回调：删除令牌缓存，失败重试一次，仍失败只记日志（账号变更已提交）。</summary>
    internal async Task UncacheAfterCommitAsync(List<string> tokens)
    {
        if (tokens.Count == 0)
        {
            return;
        }
        var keys = tokens.Select(token => (RedisKey)(RedisKeyPrefix + token)).ToArray();
        try
        {
            await redis.GetDatabase().KeyDeleteAsync(keys).ConfigureAwait(false);
        }
        catch (Exception exception) when (IsRedisFailure(exception))
        {
            LogUncacheRetry(logger, tokens.Count, SafeError(exception));
            try
            {
                await redis.GetDatabase().KeyDeleteAsync(keys).ConfigureAwait(false);
            }
            catch (Exception retryException) when (IsRedisFailure(retryException))
            {
                LogUncacheFailed(logger, tokens.Count, SafeError(retryException));
            }
        }
    }

    /// <summary>
    /// 按令牌值全局识别：Java OAuth2AccessTokenMapper#selectByAccessToken、OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore。
    /// </summary>
    private static TenantScope GlobalLookup => TenantScope.Ignore("按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore");

    /// <summary>令牌所属租户与请求租户一致时，返回令牌所属租户的作用域。</summary>
    private static TenantScope? Owned(TenantScope request, long tokenTenantId) =>
        request.IdOrNull == tokenTenantId ? TenantScope.Of(tokenTenantId) : null;

    /// <summary>签发前在事务里锁住用户行并复核状态（只对有对应用户的管理员令牌）；用户已删除或停用时返回 false。</summary>
    private async Task<bool> LockActiveUserAsync(ISqlSugarClient tx, TenantScope scope, long userId, int userType)
    {
        if (userType != UserType.Admin || userId == ClientUserId)
        {
            return true;
        }
        var user = await users.LockForTokenAsync(tx, scope, userId).ConfigureAwait(false);
        return user is not null && user.Status == CommonStatus.Enable;
    }

    private async Task<OAuth2AccessTokenDO> InsertAccessTokenAsync(ISqlSugarClient tx, OAuth2RefreshTokenDO refresh, OAuth2ClientDO client, long? operatorId)
    {
        var now = clock.Now();
        var access = new OAuth2AccessTokenDO
        {
            UserId = refresh.UserId,
            UserType = refresh.UserType,
            UserInfo = await BuildUserInfoAsync(tx, refresh.TenantId, refresh.UserId, refresh.UserType).ConfigureAwait(false),
            AccessToken = GenerateToken(),
            RefreshToken = refresh.RefreshToken,
            ClientId = client.ClientId,
            Scopes = refresh.Scopes,
            ExpiresTime = now.AddSeconds(client.AccessTokenValiditySeconds),
            TenantId = refresh.TenantId,
        };
        access.Id = await tx.InsertWithNullAuditAsync(access, now, operatorId).ConfigureAwait(false);
        return access;
    }

    /// <summary>
    /// Java buildUserInfo：管理员为 {nickname, deptId}（deptId 为字符串或 null），其它用户类型为空对象。
    /// </summary>
    private async Task<string> BuildUserInfoAsync(ISqlSugarClient db, long tenantId, long userId, int userType)
    {
        if (userId <= 0 || userType != UserType.Admin)
        {
            return "{}";
        }
        var user = await users.GetUserAsync(db, TenantScope.Of(tenantId), userId).ConfigureAwait(false)
            ?? throw new InvalidOperationException("构建令牌用户信息时用户不存在");
        var info = new JsonObject
        {
            ["nickname"] = user.Nickname,
            ["deptId"] = user.DeptId?.ToString(CultureInfo.InvariantCulture),
        };
        return info.ToJsonString(wireOptions);
    }

    private static LoginUser LoginUserOf(OAuth2AccessTokenDO token)
    {
        var info = new Dictionary<string, string>();
        try
        {
            if (JsonNode.Parse(token.UserInfo) is JsonObject json)
            {
                foreach (var (key, value) in json)
                {
                    if (value is JsonValue scalar && scalar.TryGetValue<string>(out var text))
                    {
                        info[key] = text;
                    }
                }
            }
        }
        catch (JsonException)
        {
            // 用户信息损坏时按空对象处理，与 Go 一致
        }
        IReadOnlyList<string> scopes = [];
        if (token.Scopes is { Length: > 0 })
        {
            try
            {
                scopes = JsonSerializer.Deserialize<List<string>>(token.Scopes) ?? [];
            }
            catch (JsonException)
            {
                scopes = [];
            }
        }
        return new LoginUser
        {
            Id = token.UserId,
            UserType = token.UserType,
            TenantId = token.TenantId,
            Scopes = scopes,
            ExpiresTime = token.ExpiresTime,
            Info = info,
        };
    }

    /// <summary>
    /// 删除同一刷新令牌下的访问令牌（租户内），返回实际被本次删除的访问令牌值。
    /// 锁序：先锁刷新令牌行，等并发的刷新签发提交并挡住之后的签发；再加锁读取该组访问令牌。
    /// </summary>
    private async Task<List<string>> RemoveAccessTokensByRefreshTokenAsync(ISqlSugarClient tx, TenantScope scope, string refreshToken,
        OAuth2AccessTokenDO? current, long? operatorId)
    {
        await repository.SelectRefreshTokenForUpdateAsync(tx, scope, refreshToken).ConfigureAwait(false);
        var tokens = await repository.SelectAccessTokensByRefreshTokenForUpdateAsync(tx, scope, refreshToken).ConfigureAwait(false);
        if (current is not null && tokens.All(token => token.Id != current.Id))
        {
            tokens.Add(current);
        }
        var removed = new List<string>();
        var now = clock.Now();
        // Java deleteAccessTokens：按主键升序逐个 deleteById
        foreach (var token in tokens.OrderBy(it => it.Id))
        {
            if (await repository.DeleteAccessTokenByIdAsync(tx, scope, token.Id, now, operatorId).ConfigureAwait(false))
            {
                removed.Add(token.AccessToken);
            }
        }
        return removed;
    }

    /// <summary>
    /// 提交后写 Redis 缓存（Java JsonUtils.toJsonString(OAuth2AccessTokenDO)，审计字段为 null）。失败只记日志；
    /// 写入后按令牌所属租户复核令牌行仍在，已被并发撤销或复核失败时删掉刚写的缓存（鉴权仍以数据库为准）。
    /// </summary>
    private async Task CacheAccessTokenAsync(OAuth2AccessTokenDO token)
    {
        var ttl = TimeSpan.FromSeconds(Math.Floor((token.ExpiresTime - clock.Now()).TotalSeconds));
        if (ttl <= TimeSpan.Zero)
        {
            return;
        }
        try
        {
            var value = new JsonObject
            {
                ["id"] = WireLong(token.Id),
                ["accessToken"] = token.AccessToken,
                ["refreshToken"] = token.RefreshToken,
                ["userId"] = WireLong(token.UserId),
                ["userType"] = token.UserType,
                ["userInfo"] = ParseOrNull(token.UserInfo),
                ["clientId"] = token.ClientId,
                ["scopes"] = ParseOrNull(token.Scopes),
                ["expiresTime"] = clock.ToEpochMilli(token.ExpiresTime),
                ["tenantId"] = WireLong(token.TenantId),
                ["createTime"] = null,
                ["updateTime"] = null,
                ["creator"] = null,
                ["updater"] = null,
                ["deleted"] = null,
            };
            await redis.GetDatabase().StringSetAsync(RedisKeyPrefix + token.AccessToken, value.ToJsonString(wireOptions), ttl)
                .ConfigureAwait(false);
        }
        catch (Exception exception) when (IsRedisFailure(exception))
        {
            LogCacheFailed(logger, token.UserId, SafeError(exception));
            return;
        }
        bool alive;
        try
        {
            alive = await repository.ExistsAccessTokenAsync(dbFactory.Create(), TenantScope.Of(token.TenantId), token.Id).ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            LogRecheckFailed(logger, token.UserId, SafeError(exception));
            alive = false;
        }
        if (!alive)
        {
            await UncacheAsync([token.AccessToken]).ConfigureAwait(false);
        }
    }

    private static JsonValue WireLong(long value) =>
        JsonWire.IsSafe(value) ? JsonValue.Create(value) : JsonValue.Create(value.ToString(CultureInfo.InvariantCulture));

    private static JsonNode? ParseOrNull(string? json)
    {
        if (string.IsNullOrEmpty(json))
        {
            return null;
        }
        try
        {
            return JsonNode.Parse(json);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>提交后删除 Redis 缓存，失败只记日志。</summary>
    private async Task UncacheAsync(List<string> tokens)
    {
        if (tokens.Count == 0)
        {
            return;
        }
        try
        {
            var keys = tokens.Select(token => (RedisKey)(RedisKeyPrefix + token)).ToArray();
            await redis.GetDatabase().KeyDeleteAsync(keys).ConfigureAwait(false);
        }
        catch (Exception exception) when (IsRedisFailure(exception))
        {
            LogUncacheFailed(logger, tokens.Count, SafeError(exception));
        }
    }

    /// <summary>
    /// Redis 不可用（<see cref="RedisFailures.IsRedisFailure"/>）：连接、服务端错误与命令超时。命令超时漏判时 Redis 停顿会让登录按系统异常返回。
    /// </summary>
    internal static bool IsRedisFailure(Exception exception) => RedisFailures.IsRedisFailure(exception);

    /// <summary>
    /// 应用日志只记异常的安全文本：StackExchange.Redis 默认（IncludeDetailInExceptions）在超时等消息里带上命令的键，
    /// 即 <c>oauth2_access_token:{令牌}</c>，完整异常对象会把令牌写进日志。
    /// </summary>
    private static string SafeError(Exception exception) => SafeExceptionText.Of(exception);

    [LoggerMessage(Level = LogLevel.Warning, Message = "刷新令牌不属于请求租户 tokenTenant={TokenTenant} requestTenant={RequestTenant}")]
    private static partial void LogRefreshTenantMismatch(ILogger logger, long tokenTenant, string requestTenant);

    [LoggerMessage(Level = LogLevel.Warning, Message = "退出的令牌不属于请求租户，忽略 tokenTenant={TokenTenant} requestTenant={RequestTenant}")]
    private static partial void LogLogoutTenantMismatch(ILogger logger, long tokenTenant, string requestTenant);

    [LoggerMessage(Level = LogLevel.Warning, Message = "写入访问令牌缓存失败，令牌已生效 userId={UserId} error={Error}")]
    private static partial void LogCacheFailed(ILogger logger, long userId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "复核访问令牌失败，删除刚写入的缓存 userId={UserId} error={Error}")]
    private static partial void LogRecheckFailed(ILogger logger, long userId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "清理账号的令牌缓存失败，重试一次 count={Count} error={Error}")]
    private static partial void LogUncacheRetry(ILogger logger, int count, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "清理访问令牌缓存失败 count={Count} error={Error}")]
    private static partial void LogUncacheFailed(ILogger logger, int count, string error);
}

/// <summary>
/// 令牌表查询。两张表都带 tenant_id：按令牌值全局识别时传忽略租户的作用域，其余在令牌所属租户内。
/// </summary>
internal sealed class OAuth2TokenRepository
{
    public async Task<OAuth2RefreshTokenDO?> SelectRefreshTokenAsync(ISqlSugarClient db, TenantScope scope, string token)
    {
        var rows = await db.TenantQueryable<OAuth2RefreshTokenDO>(scope).Where(it => it.RefreshToken == token).OrderBy(it => it.Id).Take(1)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public async Task<OAuth2RefreshTokenDO?> SelectRefreshTokenForUpdateAsync(ISqlSugarClient tx, TenantScope scope, string token)
    {
        var rows = await db_Refresh(tx, scope, token).ToListForUpdateAsync(tx).ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static ISugarQueryable<OAuth2RefreshTokenDO> db_Refresh(ISqlSugarClient tx, TenantScope scope, string token) =>
        tx.TenantQueryable<OAuth2RefreshTokenDO>(scope).Where(it => it.RefreshToken == token).OrderBy(it => it.Id).Take(1);

    public async Task<OAuth2AccessTokenDO?> SelectAccessTokenAsync(ISqlSugarClient db, TenantScope scope, string token)
    {
        var rows = await db.TenantQueryable<OAuth2AccessTokenDO>(scope).Where(it => it.AccessToken == token).OrderBy(it => it.Id).Take(1)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>加锁读取同一刷新令牌下的访问令牌（当前读，能看到刚提交的令牌）。</summary>
    public Task<List<OAuth2AccessTokenDO>> SelectAccessTokensByRefreshTokenForUpdateAsync(ISqlSugarClient tx, TenantScope scope, string refreshToken) =>
        tx.TenantQueryable<OAuth2AccessTokenDO>(scope).Where(it => it.RefreshToken == refreshToken).OrderBy(it => it.Id).ToListForUpdateAsync(tx);

    public async Task<bool> ExistsAccessTokenAsync(ISqlSugarClient db, TenantScope scope, long id)
    {
        var rows = await db.TenantQueryable<OAuth2AccessTokenDO>(scope).Where(it => it.Id == id).Take(1).Select(it => it.Id)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count > 0;
    }

    /// <summary>OAuth2AccessTokenMapper#deleteById：逻辑删除一条访问令牌并填充 update_time、updater（匿名为 NULL），返回是否由本次删除。</summary>
    public async Task<bool> DeleteAccessTokenByIdAsync(ISqlSugarClient tx, TenantScope scope, long id, DateTime now, long? operatorId) =>
        await tx.TenantUpdateable<OAuth2AccessTokenDO>(scope).Where(it => it.Id == id).MarkDeletedAsync(now, operatorId)
            .ConfigureAwait(false) > 0;

    /// <summary>OAuth2RefreshTokenMapper#deleteById（过期刷新）：按主键逻辑删除并填充，返回是否由本次删除。</summary>
    public async Task<bool> DeleteRefreshTokenByIdAsync(ISqlSugarClient tx, TenantScope scope, long id, DateTime now, long? operatorId) =>
        await tx.TenantUpdateable<OAuth2RefreshTokenDO>(scope).Where(it => it.Id == id).MarkDeletedAsync(now, operatorId)
            .ConfigureAwait(false) > 0;

    /// <summary>
    /// OAuth2RefreshTokenMapper#deleteByRefreshToken（登出）：delete(Wrapper) 不填充 updater、update_time，
    /// update_time 由 MySQL 列的 ON UPDATE 按库时钟写入（PostgreSQL 保持原值）。返回是否由本次删除。
    /// </summary>
    public async Task<bool> DeleteRefreshTokenAsync(ISqlSugarClient tx, TenantScope scope, string token) =>
        await tx.TenantUpdateable<OAuth2RefreshTokenDO>(scope).Where(it => it.RefreshToken == token).MarkDeletedWithoutFillAsync()
            .ConfigureAwait(false) > 0;
}
