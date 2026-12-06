package provider

import (
	"context"
	"time"

	goredis "github.com/redis/go-redis/v9"
)

// 授权 state 的缓存键前缀与有效期（yaml justauth.cache.prefix、timeout: 24h）。
const (
	StateKeyPrefix = "social_auth_state:"
	StateTTL       = 24 * time.Hour
)

// StateStore 授权 state 的存取。绑定值为「租户:用户类型:平台:社交客户端编号」，
// Consume 只在值与 binding 一致时删除并返回 true，不一致时既不通过也不消耗。
type StateStore interface {
	Save(ctx context.Context, state, binding string) error
	Consume(ctx context.Context, state, binding string) (bool, error)
}

// 原子比较并删除：并发的同一 state 只有一个请求取到。
var consumeScript = goredis.NewScript(
	"if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end")

// RedisStateStore 基于 Redis 的 StateStore。
type RedisStateStore struct {
	rdb goredis.Cmdable
}

// NewRedisStateStore 创建 Redis 版 state 存储。
func NewRedisStateStore(rdb goredis.Cmdable) *RedisStateStore {
	return &RedisStateStore{rdb: rdb}
}

// Save 写入 social_auth_state:{state}，24 小时过期。
func (s *RedisStateStore) Save(ctx context.Context, state, binding string) error {
	return s.rdb.Set(ctx, StateKeyPrefix+state, binding, StateTTL).Err()
}

// Consume Lua 比较并删除。
func (s *RedisStateStore) Consume(ctx context.Context, state, binding string) (bool, error) {
	deleted, err := consumeScript.Run(ctx, s.rdb, []string{StateKeyPrefix + state}, binding).Int64()
	if err != nil {
		return false, err
	}
	return deleted == 1, nil
}
