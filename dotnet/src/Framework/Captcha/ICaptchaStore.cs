namespace Yudao.Framework.Captcha;

/// <summary>
/// 验证码的键值存储（AJ CaptchaCacheService）。
/// </summary>
public interface ICaptchaStore
{
    /// <summary>
    /// 写入并设置过期时间。
    /// </summary>
    Task SetAsync(string key, string value, TimeSpan ttl, CancellationToken ct);

    /// <summary>
    /// 原子地读取并删除（GETDEL），同一个键并发调用时只有一个拿到值；键不存在返回 null。
    /// </summary>
    Task<string?> TakeAsync(string key, CancellationToken ct);

    /// <summary>
    /// 删除，返回删除前是否存在。
    /// </summary>
    Task<bool> DeleteAsync(string key, CancellationToken ct);
}
