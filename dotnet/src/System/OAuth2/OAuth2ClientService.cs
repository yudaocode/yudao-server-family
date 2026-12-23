using System.Security.Cryptography;
using System.Text;
using SqlSugar;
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

namespace Yudao.Module.System.OAuth2;

/// <summary>
/// 管理后台 - OAuth2 客户端，对应 Java OAuth2ClientServiceImpl 的管理方法。system_oauth2_client 没有 tenant_id 列。
/// </summary>
public interface IOAuth2ClientService
{
    Task<long> CreateOAuth2ClientAsync(long? operatorId, OAuth2ClientSaveReqVO request);

    Task UpdateOAuth2ClientAsync(long? operatorId, OAuth2ClientSaveReqVO request);

    Task DeleteOAuth2ClientAsync(long? operatorId, long id);

    Task DeleteOAuth2ClientListAsync(long? operatorId, LongList ids);

    Task<OAuth2ClientRespVO?> GetOAuth2ClientAsync(long id);

    Task<PageResult<OAuth2ClientRespVO>> GetOAuth2ClientPageAsync(OAuth2ClientPageReqVO request);
}

/// <summary>
/// <see cref="IOAuth2ClientService"/> 的实现，另供登录与刷新校验客户端（<see cref="ValidOAuthClientAsync"/>）。
/// 与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库，修改立即生效。
/// </summary>
internal sealed class OAuth2ClientService(DbFactory dbFactory, AppClock clock) : IOAuth2ClientService
{
    /// <summary>
    /// OAuth2ClientServiceImpl#validOAuthClientFromCache：客户端存在且启用。密钥、授权类型、scope、回调地址为空时不校验（登录与刷新都不传）。
    /// 回调地址必须与登记的某一项完全一致，不做前缀匹配。
    /// </summary>
    public async Task<OAuth2ClientDO> ValidOAuthClientAsync(string clientId, string? clientSecret = null, string? grantType = null,
        IReadOnlyList<string>? scopes = null, string? redirectUri = null)
    {
        var client = await SelectByClientIdAsync(dbFactory.Create(), clientId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientNotExists);
        if (client.Status == CommonStatus.Disable)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientDisable);
        }
        if (!string.IsNullOrEmpty(clientSecret) && !CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(clientSecret), Encoding.UTF8.GetBytes(client.Secret)))
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientClientSecretError);
        }
        if (!string.IsNullOrEmpty(grantType)
            && JacksonStringList.Decode(client.AuthorizedGrantTypes, "OAuth2 客户端的 authorized_grant_types")?.Contains(grantType) != true)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientAuthorizedGrantTypeNotExists);
        }
        if (scopes is { Count: > 0 } && !OAuth2Utils.ContainsAll(JacksonStringList.Decode(client.Scopes, "OAuth2 客户端的 scopes"), scopes))
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientScopeOver);
        }
        if (!string.IsNullOrEmpty(redirectUri)
            && JacksonStringList.Decode(client.RedirectUris, "OAuth2 客户端的 redirect_uris")?.Contains(redirectUri) != true)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientRedirectUriNotMatch, redirectUri);
        }
        return client;
    }

    /// <summary>OAuth2ClientServiceImpl#createOAuth2Client：先查 client_id 是否已被占用，再按请求的字段照写（BeanUtils 同名复制，含 id）。</summary>
    public async Task<long> CreateOAuth2ClientAsync(long? operatorId, OAuth2ClientSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateClientIdExistsAsync(db, null, request.ClientId!).ConfigureAwait(false);
        var row = new OAuth2ClientDO
        {
            Id = request.Id ?? 0,
            ClientId = request.ClientId!,
            Secret = request.Secret!,
            Name = request.Name!,
            Logo = request.Logo!,
            Description = request.Description,
            Status = request.Status!.Value,
            AccessTokenValiditySeconds = request.AccessTokenValiditySeconds!.Value,
            RefreshTokenValiditySeconds = request.RefreshTokenValiditySeconds!.Value,
            RedirectUris = JacksonStringList.EncodeNullable(request.RedirectUris),
            AuthorizedGrantTypes = JacksonStringList.EncodeNullable(request.AuthorizedGrantTypes),
            Scopes = JacksonStringList.EncodeNullable(request.Scopes),
            AutoApproveScopes = JacksonStringList.EncodeNullable(request.AutoApproveScopes),
            Authorities = JacksonStringList.EncodeNullable(request.Authorities),
            ResourceIds = JacksonStringList.EncodeNullable(request.ResourceIds),
            AdditionalInformation = request.AdditionalInformation,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>
    /// OAuth2ClientServiceImpl#updateOAuth2Client：先校验存在（id 为 null 时同样不存在），再校验 client_id 不被别的客户端占用；
    /// updateById 只写非 null 的字段（列表为 null 时不改，空数组写 <c>[]</c>）。
    /// </summary>
    public async Task UpdateOAuth2ClientAsync(long? operatorId, OAuth2ClientSaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is not { } id || await SelectByIdAsync(db, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientNotExists);
        }
        await ValidateClientIdExistsAsync(db, id, request.ClientId!).ConfigureAwait(false);
        var (clientId, secret, name, logo) = (request.ClientId!, request.Secret!, request.Name!, request.Logo!);
        var (status, access, refresh) = (request.Status!.Value, request.AccessTokenValiditySeconds!.Value,
            request.RefreshTokenValiditySeconds!.Value);
        var update = db.UpdateableNoTenant<OAuth2ClientDO>()
            .SetColumns(it => it.ClientId == clientId)
            .SetColumns(it => it.Secret == secret)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Logo == logo)
            .SetColumns(it => it.Status == status)
            .SetColumns(it => it.AccessTokenValiditySeconds == access)
            .SetColumns(it => it.RefreshTokenValiditySeconds == refresh);
        if (request.Description is { } description)
        {
            update = update.SetColumns(it => it.Description == description);
        }
        if (JacksonStringList.EncodeNullable(request.RedirectUris) is { } redirectUris)
        {
            update = update.SetColumns(it => it.RedirectUris == redirectUris);
        }
        if (JacksonStringList.EncodeNullable(request.AuthorizedGrantTypes) is { } grantTypes)
        {
            update = update.SetColumns(it => it.AuthorizedGrantTypes == grantTypes);
        }
        if (JacksonStringList.EncodeNullable(request.Scopes) is { } scopes)
        {
            update = update.SetColumns(it => it.Scopes == scopes);
        }
        if (JacksonStringList.EncodeNullable(request.AutoApproveScopes) is { } autoApproveScopes)
        {
            update = update.SetColumns(it => it.AutoApproveScopes == autoApproveScopes);
        }
        if (JacksonStringList.EncodeNullable(request.Authorities) is { } authorities)
        {
            update = update.SetColumns(it => it.Authorities == authorities);
        }
        if (JacksonStringList.EncodeNullable(request.ResourceIds) is { } resourceIds)
        {
            update = update.SetColumns(it => it.ResourceIds == resourceIds);
        }
        if (request.AdditionalInformation is { } additionalInformation)
        {
            update = update.SetColumns(it => it.AdditionalInformation == additionalInformation);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>OAuth2ClientServiceImpl#deleteOAuth2Client：先校验存在，逻辑删除同时写 updater 与 update_time。</summary>
    public async Task DeleteOAuth2ClientAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        if (await SelectByIdAsync(db, id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientNotExists);
        }
        await db.UpdateableNoTenant<OAuth2ClientDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>OAuth2ClientServiceImpl#deleteOAuth2ClientList：deleteByIds，不校验存在；null 成员匹配不到行，空集合不执行。</summary>
    public async Task DeleteOAuth2ClientListAsync(long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().UpdateableNoTenant<OAuth2ClientDO>().Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<OAuth2ClientRespVO?> GetOAuth2ClientAsync(long id) =>
        await SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false) is { } row ? OAuth2ClientRespVO.Of(row) : null;

    /// <summary>OAuth2ClientMapper#selectPage：name 模糊、status 精确，按 id 倒序。</summary>
    public async Task<PageResult<OAuth2ClientRespVO>> GetOAuth2ClientPageAsync(OAuth2ClientPageReqVO request)
    {
        var db = dbFactory.Create();
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<OAuth2ClientDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(OAuth2ClientRespVO.Of);
    }

    private static async Task<OAuth2ClientDO?> SelectByIdAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<OAuth2ClientDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>OAuth2ClientMapper#selectByClientId：selectOne，库里同一 client_id 有多行时按系统异常。</summary>
    private static Task<OAuth2ClientDO?> SelectByClientIdAsync(ISqlSugarClient db, string clientId) =>
        db.QueryableNoTenant<OAuth2ClientDO>().Where(it => it.ClientId == clientId).OrderBy(it => it.Id).SelectOneAsync("OAuth2 客户端 clientId");

    /// <summary>OAuth2ClientServiceImpl#validateClientIdExists：查到另一条（或新建时查到任何一条）即报编号已存在。</summary>
    private static async Task ValidateClientIdExistsAsync(ISqlSugarClient db, long? id, string clientId)
    {
        var found = await SelectByClientIdAsync(db, clientId).ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientExists);
        }
    }
}
