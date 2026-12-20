package ratelimiter

import (
	"context"
	"crypto/rand"
	"strconv"

	goredis "github.com/redis/go-redis/v9"
)

// KeyPrefix Redis 键前缀，对应 Java RateLimiterRedisDAO 的 RATE_LIMITER（rate_limiter:%s）。
const KeyPrefix = "rate_limiter:"

// RedisStore 限流的 Redis 访问，对应 Java RateLimiterRedisDAO（Redisson RRateLimiter，RateType.OVERALL）。
//
// 与 Redisson 用同一套数据结构，可与 Java 节点共享同一个限流器：
//   - 配置键 `rate_limiter:{key}`（Hash）：rate=窗口内次数、interval=窗口毫秒、type=0（OVERALL）；
//   - 剩余额度键 `{rate_limiter:{key}}:value`（String）；
//   - 已发放许可键 `{rate_limiter:{key}}:permits`（ZSET，score 为发放时刻毫秒，member 为 struct.pack("Bc0I", 随机串长度, 随机串, 许可数)）。
//
// Java 是多条命令：getConfig 为空则 trySetRate(OVERALL, count, interval) 并 expire(interval)；配置不同则 setRate
// （覆盖配置并清空额度）并 expire(interval)；最后 tryAcquire() 取 1 个许可。这里合并进一个脚本，整体原子；
// 取许可部分是 Redisson 的令牌桶脚本。与 Redisson 的差异：当前时刻取 Redis 服务器的 TIME（Redisson 取客户端时间），
// 避免各节点时钟不一致；返回 0 表示拿到许可，正数为需要等待的毫秒。
type RedisStore struct {
	client goredis.Scripter
}

// NewRedisStore 创建 Redis 限流存储。
func NewRedisStore(client goredis.Scripter) *RedisStore {
	return &RedisStore{client: client}
}

// FormatKey 配置键：rate_limiter:{key}。
func FormatKey(key string) string {
	return KeyPrefix + key
}

// suffixName Redisson suffixName：`{name}:suffix`，花括号让三个键落在同一个 Cluster 槽。
func suffixName(name, suffix string) string {
	return "{" + name + "}:" + suffix
}

// KEYS：1 配置键、2 value 键、3 permits 键；ARGV：1 count、2 窗口毫秒、3 8 字节随机串。
var acquireScript = goredis.NewScript(`
local time = redis.call('time')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local count = tonumber(ARGV[1])
local interval = tonumber(ARGV[2])

-- 1. 不存在则 trySetRate；存在但配置不同则 setRate（清空额度）；两种情况都 expire(窗口)
local rate = redis.call('hget', KEYS[1], 'rate')
if rate == false then
    redis.call('hsetnx', KEYS[1], 'rate', ARGV[1])
    redis.call('hsetnx', KEYS[1], 'interval', ARGV[2])
    redis.call('hsetnx', KEYS[1], 'type', '0')
    redis.call('pexpire', KEYS[1], interval)
else
    local oldInterval = redis.call('hget', KEYS[1], 'interval')
    local oldType = redis.call('hget', KEYS[1], 'type')
    if not (oldType == '0' and tonumber(rate) == count and tonumber(oldInterval) == interval) then
        redis.call('hset', KEYS[1], 'rate', ARGV[1])
        redis.call('hset', KEYS[1], 'interval', ARGV[2])
        redis.call('hset', KEYS[1], 'type', '0')
        redis.call('del', KEYS[2], KEYS[3])
        redis.call('pexpire', KEYS[1], interval)
    end
end

-- 2. tryAcquire(1)：Redisson RRateLimiter 的令牌桶脚本（OVERALL）
local currentValue = redis.call('get', KEYS[2])
local res = 0
if currentValue ~= false then
    local expiredValues = redis.call('zrangebyscore', KEYS[3], 0, now - interval)
    local released = 0
    for i, v in ipairs(expiredValues) do
        local random, permits = struct.unpack('Bc0I', v)
        released = released + permits
    end

    if released > 0 then
        redis.call('zremrangebyscore', KEYS[3], 0, now - interval)
        if tonumber(currentValue) + released > count then
            currentValue = count - redis.call('zcard', KEYS[3])
        else
            currentValue = tonumber(currentValue) + released
        end
        redis.call('set', KEYS[2], currentValue)
    end

    if tonumber(currentValue) < 1 then
        local firstValue = redis.call('zrange', KEYS[3], 0, 0, 'withscores')
        res = 3 + interval - (now - tonumber(firstValue[2]))
    else
        redis.call('zadd', KEYS[3], now, struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], 1))
        redis.call('decrby', KEYS[2], 1)
    end
else
    redis.call('set', KEYS[2], count)
    redis.call('zadd', KEYS[3], now, struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], 1))
    redis.call('decrby', KEYS[2], 1)
end

local ttl = redis.call('pttl', KEYS[1])
if ttl > 0 then
    redis.call('pexpire', KEYS[2], ttl)
    redis.call('pexpire', KEYS[3], ttl)
end
return res
`)

// TryAcquire 在 intervalSeconds 秒的窗口内最多放行 count 次，取 1 个许可；拿到为 true，被限流为 false。
func (s *RedisStore) TryAcquire(ctx context.Context, key string, count int, intervalSeconds int64) (bool, error) {
	name := FormatKey(key)
	random := make([]byte, 8)
	_, _ = rand.Read(random) // crypto/rand.Read 不会失败
	wait, err := acquireScript.Run(ctx, s.client,
		[]string{name, suffixName(name, "value"), suffixName(name, "permits")},
		strconv.Itoa(count), strconv.FormatInt(intervalSeconds*1000, 10), string(random)).Int64()
	if err != nil {
		return false, err
	}
	return wait == 0, nil
}
