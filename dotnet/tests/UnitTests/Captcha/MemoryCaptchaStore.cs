using Yudao.Framework.Captcha;

namespace Yudao.UnitTests.Captcha;

/// <summary>
/// 单元测试用的存储：Take 在一把锁内读删，模拟 Redis GETDEL 的原子性。
/// </summary>
internal sealed class MemoryCaptchaStore : ICaptchaStore
{
    private readonly object _lock = new();
    private readonly Dictionary<string, string> _data = [];

    public Task SetAsync(string key, string value, TimeSpan ttl, CancellationToken ct)
    {
        lock (_lock)
        {
            _data[key] = value;
        }
        return Task.CompletedTask;
    }

    public Task<string?> TakeAsync(string key, CancellationToken ct)
    {
        lock (_lock)
        {
            string? value = _data.GetValueOrDefault(key);
            _data.Remove(key);
            return Task.FromResult(value);
        }
    }

    public Task<bool> DeleteAsync(string key, CancellationToken ct)
    {
        lock (_lock)
        {
            return Task.FromResult(_data.Remove(key));
        }
    }

    public int Count
    {
        get
        {
            lock (_lock)
            {
                return _data.Count;
            }
        }
    }

    public string? Peek(string key)
    {
        lock (_lock)
        {
            return _data.GetValueOrDefault(key);
        }
    }

    public void Put(string key, string value)
    {
        lock (_lock)
        {
            _data[key] = value;
        }
    }

    public List<string> KeysWithPrefix(string prefix)
    {
        lock (_lock)
        {
            return _data.Keys.Where(key => key.StartsWith(prefix, StringComparison.Ordinal)).ToList();
        }
    }
}
