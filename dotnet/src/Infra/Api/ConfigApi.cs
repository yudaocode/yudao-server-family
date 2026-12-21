using Yudao.Module.Infra.Config;

namespace Yudao.Module.Infra.Api;

/// <summary>
/// ConfigApi：供其它模块读取参数配置。
/// </summary>
public interface IConfigApi
{
    /// <summary>ConfigApi#getConfigValueByKey：参数不存在返回 null；不校验是否可见（与管理端 get-value-by-key 不同）；键名对应多行按系统异常。</summary>
    Task<string?> GetConfigValueByKeyAsync(string key);
}

internal sealed class ConfigApi(ConfigService configService) : IConfigApi
{
    public Task<string?> GetConfigValueByKeyAsync(string key) => configService.GetConfigValueForApiAsync(key);
}
