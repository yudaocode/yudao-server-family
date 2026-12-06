using Yudao.Framework.Common;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.OAuth2;

/// <summary>
/// OAuth2 客户端，对应 Java OAuth2ClientServiceImpl#validOAuthClientFromCache（本阶段只用到校验）。
/// system_oauth2_client 没有 tenant_id 列。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
/// </summary>
internal sealed class OAuth2ClientService(DbFactory dbFactory)
{
    /// <summary>
    /// 客户端存在且启用（不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传）。
    /// </summary>
    public async Task<OAuth2ClientDO> ValidOAuthClientAsync(string clientId)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<OAuth2ClientDO>()
            .Where(it => it.ClientId == clientId).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        var client = rows.Count == 0 ? throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientNotExists) : rows[0];
        return client.Status == SystemEnums.StatusDisable ? throw ServiceException.Of(ErrorCodeConstants.OAuth2ClientDisable) : client;
    }
}
