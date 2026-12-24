using System.Buffers.Binary;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.Logging;
using SqlSugar;
using StackExchange.Redis;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Social.Provider;

namespace Yudao.Module.System.Social;

/// <summary>
/// 管理后台 - 社交客户端，对应 Java SocialClientServiceImpl 的管理方法。按租户隔离。
/// </summary>
public interface ISocialClientService
{
    Task<long> CreateSocialClientAsync(TenantScope scope, long? operatorId, SocialClientSaveReqVO request);

    Task UpdateSocialClientAsync(TenantScope scope, long? operatorId, SocialClientSaveReqVO request);

    Task DeleteSocialClientAsync(TenantScope scope, long? operatorId, long id);

    Task DeleteSocialClientListAsync(TenantScope scope, long? operatorId, LongList ids);

    Task<SocialClientRespVO?> GetSocialClientAsync(TenantScope scope, long id);

    Task<PageResult<SocialClientRespVO>> GetSocialClientPageAsync(TenantScope scope, SocialClientPageReqVO request);
}

/// <summary>
/// 管理后台 - 社交用户，对应 Java SocialUserServiceImpl。绑定、解绑与绑定列表的租户由 Controller 取登录用户自己的租户。
/// </summary>
public interface ISocialUserService
{
    /// <summary>个人中心绑定（只向平台换码，不取用社交登录留下的接续记录）。返回 openid。</summary>
    Task<string> BindSocialUserAsync(TenantScope scope, long? operatorId, long userId, int userType, SocialUserBindReqVO request);

    Task UnbindSocialUserAsync(TenantScope scope, long userId, int userType, SocialUserUnbindReqVO request);

    Task<IReadOnlyList<SocialUserRespVO>> GetSocialUserListAsync(TenantScope scope, long userId, int userType);

    Task<SocialUserRespVO?> GetSocialUserAsync(TenantScope scope, long id);

    Task<PageResult<SocialUserRespVO>> GetSocialUserPageAsync(TenantScope scope, SocialUserPageReqVO request);
}

/// <summary>账号密码登录时的绑定可以取用社交登录留下的接续记录；个人中心绑定只向平台换码。</summary>
internal enum SocialBindPurpose
{
    Login = 1,
    Profile,
}

/// <summary>社交平台的配置：测试开关 <c>YUDAO_SOCIAL_API_BASE_OVERRIDE</c>，所有平台请求改发到该地址（只接受 http://127.0.0.1:端口）。</summary>
public sealed record SocialOptions(string? ApiBaseOverride);

/// <summary>
/// <see cref="ISocialClientService"/>、<see cref="ISocialUserService"/> 的实现，另供管理端认证取授权地址、社交登录与登录绑定。
/// 平台请求在 <see cref="SocialPlatformClient"/>（JustAuth 1.16.7 的移植，与 Go social/provider 一致）。与 Java 的差异见
/// dotnet/AGENTS.md「社交登录的差异」：
/// <list type="bullet">
/// <item>凭据只取启用的社交客户端，不合并 yaml 的全局配置；</item>
/// <item>每次登录、绑定都校验并一次性消费 state、向平台换码，不按 type + code + state 复用历史社交用户；未绑定的社交登录留一条
/// 10 分钟的接续记录，供随后的账号密码登录绑定；</item>
/// <item>不保存、不返回可复用的授权材料（令牌、授权码、state）；</item>
/// <item>绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户、保存社交用户、替换绑定。</item>
/// </list>
/// </summary>
internal sealed partial class SocialService(
    DbFactory dbFactory,
    AppClock clock,
    IConnectionMultiplexer redis,
    SocialPlatformClient platform,
    ILogger<SocialService> logger) : ISocialClientService, ISocialUserService
{
    /// <summary>system_social_user 各列的最大字符数。</summary>
    private const int NicknameMaxChars = 32;
    private const int AvatarMaxChars = 255;

    /// <summary>未绑定的社交登录留给「账号密码登录并绑定」的接续记录。</summary>
    private static readonly TimeSpan ContinuationTtl = TimeSpan.FromMinutes(10);
    internal const string ContinuationKeyPrefix = "social_auth_continuation:";

    private static ServiceException AuthFailure(string reason) => ServiceException.Of(ErrorCodeConstants.SocialUserAuthFailure, reason);

    // ========== 社交客户端 ==========

    /// <summary>SocialClientServiceImpl#createSocialClient：校验同一用户类型、平台只有一个，再按请求照写（含 id）。</summary>
    public async Task<long> CreateSocialClientAsync(TenantScope scope, long? operatorId, SocialClientSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateClientUniqueAsync(db, scope, null, request.UserType!.Value, request.SocialType!.Value).ConfigureAwait(false);
        var row = new SocialClientDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            SocialType = request.SocialType!.Value,
            UserType = request.UserType!.Value,
            ClientId = request.ClientId!,
            ClientSecret = request.ClientSecret!,
            AgentId = request.AgentId,
            PublicKey = request.PublicKey,
            Status = request.Status!.Value,
            TenantId = scope.InsertId,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>SocialClientServiceImpl#updateSocialClient：先校验存在（id 为 null 时查不到）与唯一，再只写非 null 的字段。</summary>
    public async Task UpdateSocialClientAsync(TenantScope scope, long? operatorId, SocialClientSaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is not { } id || await SelectClientAsync(db, scope, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.SocialClientNotExists);
        }
        var (userType, socialType) = (request.UserType!.Value, request.SocialType!.Value);
        await ValidateClientUniqueAsync(db, scope, id, userType, socialType).ConfigureAwait(false);
        var (name, clientId, clientSecret, status) = (request.Name!, request.ClientId!, request.ClientSecret!, request.Status!.Value);
        var update = db.TenantUpdateable<SocialClientDO>(scope)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.SocialType == socialType)
            .SetColumns(it => it.UserType == userType)
            .SetColumns(it => it.ClientId == clientId)
            .SetColumns(it => it.ClientSecret == clientSecret)
            .SetColumns(it => it.Status == status);
        if (request.AgentId is { } agentId)
        {
            update = update.SetColumns(it => it.AgentId == agentId);
        }
        if (request.PublicKey is { } publicKey)
        {
            update = update.SetColumns(it => it.PublicKey == publicKey);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>SocialClientServiceImpl#deleteSocialClient：先校验存在，逻辑删除同时写 updater 与 update_time。</summary>
    public async Task DeleteSocialClientAsync(TenantScope scope, long? operatorId, long id)
    {
        var db = dbFactory.Create();
        if (await SelectClientAsync(db, scope, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.SocialClientNotExists);
        }
        await db.TenantUpdateable<SocialClientDO>(scope).Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>SocialClientServiceImpl#deleteSocialClientList：deleteByIds，不校验存在；空集合不执行。</summary>
    public async Task DeleteSocialClientListAsync(TenantScope scope, long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().TenantUpdateable<SocialClientDO>(scope).Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<SocialClientRespVO?> GetSocialClientAsync(TenantScope scope, long id) =>
        await SelectClientAsync(dbFactory.Create(), scope, id).ConfigureAwait(false) is { } row ? SocialClientRespVO.Of(row) : null;

    /// <summary>SocialClientMapper#selectPage：name、clientId 模糊，socialType、userType、status 精确，按 id 倒序。</summary>
    public async Task<PageResult<SocialClientRespVO>> GetSocialClientPageAsync(TenantScope scope, SocialClientPageReqVO request)
    {
        var db = dbFactory.Create();
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<SocialClientDO>(scope)
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.SocialType is not null, it => it.SocialType == request.SocialType)
                .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                .WhereIF(StringUtils.HasText(request.ClientId), it => it.ClientId.Contains(request.ClientId!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(SocialClientRespVO.Of);
    }

    private static async Task<SocialClientDO?> SelectClientAsync(ISqlSugarClient db, TenantScope scope, long id)
    {
        var rows = await db.TenantQueryable<SocialClientDO>(scope).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>
    /// SocialClientServiceImpl#validateSocialClientUnique：同租户、同用户类型、同平台已有另一条即报错。库里已有多条时照 Java selectOne
    /// 按系统异常。
    /// </summary>
    private static async Task ValidateClientUniqueAsync(ISqlSugarClient db, TenantScope scope, long? id, int userType, int socialType)
    {
        var found = await db.TenantQueryable<SocialClientDO>(scope).Where(it => it.SocialType == socialType && it.UserType == userType)
            .OrderBy(it => it.Id).SelectOneAsync("社交客户端 socialType + userType").ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.SocialClientUnique);
        }
    }

    // ========== 授权 ==========

    /// <summary>启用的社交客户端构造出的授权请求，带客户端编号与凭据指纹（接续记录按指纹核对）。</summary>
    private sealed record BuiltRequest(SocialAuthRequest Request, long ClientRowId, string Fingerprint);

    /// <summary>
    /// 社交客户端的凭据指纹：数据行编号与应用编号、密钥、agentId、公钥按 8 字节大端长度前缀拼接后的 SHA-256。同一数据行原地换了凭据时
    /// 随之改变，只改名称等其它列时不变；只存摘要，不存凭据本身。
    /// </summary>
    internal static string ClientFingerprint(long id, string clientId, string clientSecret, string? agentId, string? publicKey)
    {
        using var hasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> length = stackalloc byte[8];
        foreach (var part in new[] { id.ToString(CultureInfo.InvariantCulture), clientId, clientSecret, agentId ?? "", publicKey ?? "" })
        {
            var bytes = Encoding.UTF8.GetBytes(part);
            BinaryPrimitives.WriteUInt64BigEndian(length, (ulong)bytes.Length);
            hasher.AppendData(length);
            hasher.AppendData(bytes);
        }
        return Convert.ToHexStringLower(hasher.GetHashAndReset());
    }

    /// <summary>
    /// Java buildAuthRequest：平台 → 本租户该用户类型的社交客户端（selectOne，须启用）→ 构造请求。凭据不完整、回调地址不合法等按授权失败返回。
    /// </summary>
    private async Task<BuiltRequest> BuildAuthRequestAsync(TenantScope scope, int socialType, int userType, string? redirectUri)
    {
        if (SocialSources.Of(socialType) is null)
        {
            throw AuthFailure("社交平台未开启");
        }
        var rows = await dbFactory.Create().TenantQueryable<SocialClientDO>(scope)
            .Where(it => it.SocialType == socialType && it.UserType == userType).Take(2).ToListAsync().ConfigureAwait(false);
        if (rows.Count > 1)
        {
            // MyBatis-Plus selectOne 多于一行抛 TooManyResultsException，按系统异常处理
            throw new InvalidOperationException("社交客户端有多行");
        }
        if (rows.Count == 0 || rows[0].Status != CommonStatus.Enable)
        {
            throw AuthFailure("社交平台未配置");
        }
        var found = rows[0];
        var credentials = new SocialCredentials(found.ClientId, found.ClientSecret, found.AgentId ?? "", found.PublicKey ?? "");
        SocialAuthRequest request;
        try
        {
            request = SocialPlatformClient.NewRequest(socialType, credentials, redirectUri);
        }
        catch (SocialAuthException e)
        {
            throw AuthFailure(e.Message);
        }
        return new BuiltRequest(request, found.Id,
            ClientFingerprint(found.Id, found.ClientId, found.ClientSecret, found.AgentId, found.PublicKey));
    }

    /// <summary>授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。</summary>
    internal static string StateBinding(TenantScope scope, int userType, int socialType, long clientRowId) =>
        string.Create(CultureInfo.InvariantCulture, $"{scope.IdOrNull ?? 0}:{userType}:{socialType}:{clientRowId}");

    /// <summary>
    /// Java getAuthorizeUrl：state 为去掉连字符的 UUID，写入 Redis 24 小时。小程序、支付宝没有授权地址，按系统异常。
    /// </summary>
    public async Task<string> GetAuthorizeUrlAsync(TenantScope scope, int socialType, int userType, string redirectUri)
    {
        var built = await BuildAuthRequestAsync(scope, socialType, userType, redirectUri).ConfigureAwait(false);
        var state = Guid.NewGuid().ToString("N");
        string? url;
        try
        {
            url = await platform.AuthorizeUrlAsync(built.Request, state, StateBinding(scope, userType, socialType, built.ClientRowId))
                .ConfigureAwait(false);
        }
        catch (SocialAuthException e)
        {
            throw AuthFailure(e.Message);
        }
        return url ?? throw new InvalidOperationException(
            $"{built.Request.Source.Name()} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code");
    }

    /// <summary>
    /// Java getAuthUser：失败报授权失败（JustAuth 文案）；没有用户标识报「未获取到用户标识」。运行日志不记 state 与授权码。
    /// </summary>
    private async Task<SocialAuthUser> GetAuthUserAsync(TenantScope scope, int userType, int socialType, BuiltRequest built, string code, string state)
    {
        SocialAuthUser user;
        try
        {
            user = await platform.LoginAsync(built.Request, code, state, StateBinding(scope, userType, socialType, built.ClientRowId))
                .ConfigureAwait(false);
        }
        catch (SocialAuthException e)
        {
            LogAuthUser(logger, socialType, e.Code, e.Message);
            throw AuthFailure(e.Message);
        }
        LogAuthUser(logger, socialType, 2000, "");
        if (string.IsNullOrWhiteSpace(user.Uuid))
        {
            throw AuthFailure("未获取到用户标识");
        }
        return user;
    }

    // ========== 社交用户 ==========

    /// <summary>按字符（Unicode 码点）截断。</summary>
    internal static string Clip(string value, int maxChars)
    {
        var (count, index) = (0, 0);
        foreach (var rune in value.EnumerateRunes())
        {
            if (count == maxChars)
            {
                return value[..index];
            }
            index += rune.Utf16SequenceLength;
            count++;
        }
        return value;
    }

    /// <summary>
    /// Java authSocialUser 的保存部分：按 type + openid（取编号最小的一条）更新，否则插入。不保存可复用的授权材料：token 为 NULL、
    /// code 为空串、state 为 NULL，原始数据去掉凭据字段；昵称、头像超过列宽时截断，昵称为空时插入空串（Java 写库失败）。
    /// </summary>
    private async Task<SocialUserDO> SaveSocialUserAsync(ISqlSugarClient db, TenantScope scope, int socialType, SocialAuthUser user, long? operatorId)
    {
        var rawToken = SocialJson.FitColumn(SocialJson.RawTokenJson(user.Token));
        var rawUser = SocialJson.RawUserInfoJson(user.RawUserInfo);
        var nickname = user.Nickname is { } n ? Clip(n, NicknameMaxChars) : null;
        var avatar = user.Avatar is { } a ? Clip(a, AvatarMaxChars) : null;
        var openid = user.Uuid;
        var now = clock.Now();
        var existing = await SelectSocialUserAsync(db, scope, socialType, openid).ConfigureAwait(false);
        long id;
        if (existing is not null)
        {
            id = existing.Id;
            var update = db.TenantUpdateable<SocialUserDO>(scope)
                .SetColumns(it => it.Type == socialType)
                .SetColumns(it => it.Code == "")
                .SetColumns(it => it.State == null)
                .SetColumns(it => it.Token == null)
                .SetColumns(it => it.Openid == openid)
                .SetColumns(it => it.RawTokenInfo == rawToken)
                .SetColumns(it => it.RawUserInfo == rawUser);
            if (nickname is not null)
            {
                update = update.SetColumns(it => it.Nickname == nickname);
            }
            if (avatar is not null)
            {
                update = update.SetColumns(it => it.Avatar == avatar);
            }
            await update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
        }
        else
        {
            var row = new SocialUserDO
            {
                Type = socialType,
                Openid = openid,
                RawTokenInfo = rawToken,
                Nickname = nickname ?? "",
                Avatar = avatar,
                RawUserInfo = rawUser,
                Code = "",
                TenantId = scope.InsertId,
            };
            id = await db.InsertAsync(row, now, operatorId).ConfigureAwait(false);
        }
        var rows = await db.TenantQueryable<SocialUserDO>(scope).Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? throw new InvalidOperationException("社交用户不能为空") : rows[0];
    }

    /// <summary>SocialUserMapper#selectByTypeAndOpenid（selectFirstOne）：库里有多行时取一行、不报错，这里取编号最小的一行。</summary>
    private static async Task<SocialUserDO?> SelectSocialUserAsync(ISqlSugarClient db, TenantScope scope, int socialType, string openid)
    {
        var rows = await db.TenantQueryable<SocialUserDO>(scope).Where(it => it.Type == socialType && it.Openid == openid).OrderBy(it => it.Id)
            .Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>接续记录的值：换码得到的社交用户与当时社交客户端的凭据指纹。</summary>
    private sealed record Continuation(
        [property: JsonPropertyName("socialUserId")] long SocialUserId,
        [property: JsonPropertyName("clientFingerprint")] string ClientFingerprint);

    /// <summary>按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。</summary>
    internal static string ContinuationKey(long tenantId, int userType, int socialType, string code, string state)
    {
        var digest = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(code + "\n" + state)));
        return string.Create(CultureInfo.InvariantCulture, $"{ContinuationKeyPrefix}{tenantId}:{userType}:{socialType}:{digest}");
    }

    /// <summary>
    /// Java getSocialUserByCode（社交登录）：校验并消费 state、向平台换取用户并保存，再查绑定的用户编号（没有绑定时为 null）。不在事务里，
    /// 与 Java 一致。未绑定时写一条 10 分钟的接续记录，供随后带同一 code、state 的账号密码登录在密码通过后取用。
    /// </summary>
    public async Task<long?> GetSocialUserByCodeAsync(TenantScope scope, int userType, int socialType, string code, string state)
    {
        var built = await BuildAuthRequestAsync(scope, socialType, userType, null).ConfigureAwait(false);
        var user = await GetAuthUserAsync(scope, userType, socialType, built, code, state).ConfigureAwait(false);
        var db = dbFactory.Create();
        var saved = await SaveSocialUserAsync(db, scope, socialType, user, null).ConfigureAwait(false);
        var binds = await db.TenantQueryable<SocialUserBindDO>(scope).Where(it => it.UserType == userType && it.SocialUserId == saved.Id)
            .Take(2).ToListAsync().ConfigureAwait(false);
        if (binds.Count > 1)
        {
            throw new InvalidOperationException("社交绑定有多行");
        }
        if (binds.Count == 1)
        {
            return binds[0].UserId;
        }
        var value = JsonSerializer.Serialize(new Continuation(saved.Id, built.Fingerprint));
        await redis.GetDatabase().StringSetAsync(ContinuationKey(scope.InsertId, userType, socialType, code, state), value, ContinuationTtl)
            .ConfigureAwait(false);
        return null;
    }

    public Task<string> BindSocialUserAsync(TenantScope scope, long? operatorId, long userId, int userType, SocialUserBindReqVO request) =>
        BindSocialUserAsync(scope, operatorId, userId, userType, request.Type!.Value, request.Code!, request.State!, SocialBindPurpose.Profile);

    /// <summary>
    /// Java bindSocialUser：取得社交用户后，在一个事务里锁定被绑定的用户（本租户、未删除、未禁用）、保存社交用户、删除该社交用户已有的
    /// 绑定与该用户在同一平台的绑定，再插入新绑定。平台请求在事务外。返回 openid。
    /// </summary>
    public async Task<string> BindSocialUserAsync(TenantScope scope, long? operatorId, long userId, int userType, int socialType, string code,
        string state, SocialBindPurpose purpose)
    {
        var built = await BuildAuthRequestAsync(scope, socialType, userType, null).ConfigureAwait(false);
        long? continuedId = null;
        if (purpose == SocialBindPurpose.Login)
        {
            var value = await redis.GetDatabase().StringGetDeleteAsync(ContinuationKey(scope.InsertId, userType, socialType, code, state))
                .ConfigureAwait(false);
            if (value.HasValue)
            {
                var record = JsonSerializer.Deserialize<Continuation>(value.ToString())
                    ?? throw new InvalidOperationException("社交登录的接续记录为空");
                if (record.ClientFingerprint != built.Fingerprint)
                {
                    throw AuthFailure("社交平台配置已变更，请重新授权");
                }
                continuedId = record.SocialUserId;
            }
        }
        SocialAuthUser? fetched = null;
        if (continuedId is null)
        {
            fetched = await GetAuthUserAsync(scope, userType, socialType, built, code, state).ConfigureAwait(false);
        }
        return await dbFactory.InTransactionAsync(async tx =>
        {
            var users = await tx.TenantQueryable<AdminUserDO>(scope).Where(it => it.Id == userId).Take(1).ToListForUpdateAsync(tx)
                .ConfigureAwait(false);
            if (users.Count == 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.UserNotExists);
            }
            if (users[0].Status == CommonStatus.Disable)
            {
                throw ServiceException.Of(ErrorCodeConstants.UserIsDisable, users[0].Nickname);
            }
            SocialUserDO socialUser;
            if (continuedId is { } socialUserId)
            {
                var rows = await tx.TenantQueryable<SocialUserDO>(scope).Where(it => it.Id == socialUserId).Take(1).ToListForUpdateAsync(tx)
                    .ConfigureAwait(false);
                socialUser = rows.Count == 0 ? throw AuthFailure("社交用户不存在，请重新授权") : rows[0];
            }
            else
            {
                socialUser = await SaveSocialUserAsync(tx, scope, socialType, fetched!, operatorId).ConfigureAwait(false);
            }
            var (boundSocialUserId, boundType) = (socialUser.Id, socialUser.Type);
            await tx.TenantUpdateable<SocialUserBindDO>(scope).Where(it => it.UserType == userType && it.SocialUserId == boundSocialUserId)
                .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
            await tx.TenantUpdateable<SocialUserBindDO>(scope)
                .Where(it => it.UserType == userType && it.UserId == userId && it.SocialType == boundType)
                .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
            var bind = new SocialUserBindDO
            {
                UserId = userId,
                UserType = userType,
                SocialType = boundType,
                SocialUserId = boundSocialUserId,
                TenantId = scope.InsertId,
            };
            await tx.InsertAsync(bind, clock.Now(), operatorId).ConfigureAwait(false);
            return socialUser.Openid;
        }).ConfigureAwait(false);
    }

    /// <summary>
    /// Java unbindSocialUser：按 type + openid 找社交用户，找不到报 1_002_018_001；删除本人在该平台的全部绑定
    /// （同 Java）。type 或 openid 为 null 时同样找不到。
    /// </summary>
    public async Task UnbindSocialUserAsync(TenantScope scope, long userId, int userType, SocialUserUnbindReqVO request)
    {
        if (request.Type is not { } type || request.Openid is not { } openid)
        {
            throw ServiceException.Of(ErrorCodeConstants.SocialUserNotFound);
        }
        var db = dbFactory.Create();
        var found = await SelectSocialUserAsync(db, scope, type, openid).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.SocialUserNotFound);
        var socialType = found.Type;
        await db.TenantUpdateable<SocialUserBindDO>(scope)
            .Where(it => it.UserType == userType && it.UserId == userId && it.SocialType == socialType)
            .MarkDeletedWithoutFillAsync().ConfigureAwait(false);
    }

    /// <summary>Java getSocialUserList：用户的绑定 → 社交用户（按编号升序），只返回精简信息。</summary>
    public async Task<IReadOnlyList<SocialUserRespVO>> GetSocialUserListAsync(TenantScope scope, long userId, int userType)
    {
        var db = dbFactory.Create();
        var socialUserIds = await db.TenantQueryable<SocialUserBindDO>(scope).Where(it => it.UserId == userId && it.UserType == userType)
            .Select(it => it.SocialUserId).ToListAsync().ConfigureAwait(false);
        if (socialUserIds.Count == 0)
        {
            return [];
        }
        var rows = await db.TenantQueryable<SocialUserDO>(scope).Where(it => socialUserIds.Contains(it.Id)).OrderBy(it => it.Id)
            .ToListAsync().ConfigureAwait(false);
        return rows.Select(SocialUserRespVO.BriefOf).ToList();
    }

    public async Task<SocialUserRespVO?> GetSocialUserAsync(TenantScope scope, long id)
    {
        var rows = await dbFactory.Create().TenantQueryable<SocialUserDO>(scope).Where(it => it.Id == id).Take(1).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count == 0 ? null : SocialUserRespVO.Of(rows[0]);
    }

    /// <summary>SocialUserMapper#selectPage：type 精确，nickname、openid 模糊，createTime 区间，按 id 倒序。</summary>
    public async Task<PageResult<SocialUserRespVO>> GetSocialUserPageAsync(TenantScope scope, SocialUserPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<SocialUserDO>(scope)
                .WhereIF(request.Type is not null, it => it.Type == request.Type)
                .WhereIF(StringUtils.HasText(request.Nickname), it => it.Nickname!.Contains(request.Nickname!))
                .WhereIF(StringUtils.HasText(request.Openid), it => it.Openid.Contains(request.Openid!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(SocialUserRespVO.Of);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "[getAuthUser][请求社交平台] socialType={SocialType} code={Code} msg={Msg}")]
    private static partial void LogAuthUser(ILogger logger, int socialType, int code, string msg);
}
