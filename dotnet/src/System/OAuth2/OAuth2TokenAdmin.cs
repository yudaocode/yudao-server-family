using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.OAuth2;

/// <summary>管理后台 - OAuth2.0 令牌的查询（OAuth2TokenServiceImpl#getAccessTokenPage）；删除走 AdminAuthService#logout。</summary>
public interface IOAuth2TokenService
{
    Task<PageResult<OAuth2AccessTokenRespVO>> GetAccessTokenPageAsync(TenantScope scope, OAuth2AccessTokenPageReqVO request);
}

internal sealed partial class OAuth2TokenService : IOAuth2TokenService
{
    /// <summary>
    /// OAuth2AccessTokenMapper#selectPage：请求租户内 user_id、user_type 精确，client_id 模糊，只取未过期的（expires_time 晚于
    /// 当前时间），按 id 倒序。
    /// </summary>
    public async Task<PageResult<OAuth2AccessTokenRespVO>> GetAccessTokenPageAsync(TenantScope scope, OAuth2AccessTokenPageReqVO request)
    {
        var db = dbFactory.Create();
        var now = clock.Now();
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<OAuth2AccessTokenDO>(scope)
                .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                .WhereIF(StringUtils.HasText(request.ClientId), it => it.ClientId.Contains(request.ClientId!))
                .Where(it => it.ExpiresTime > now),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(OAuth2AccessTokenRespVO.Of);
    }
}
