package idempotent

import (
	"context"
	"errors"
	"time"

	goredis "github.com/redis/go-redis/v9"
)

// KeyPrefix Redis 键前缀，对应 Java IdempotentRedisDAO 的 IDEMPOTENT（idempotent:%s）。
const KeyPrefix = "idempotent:"

// RedisStore 幂等的 Redis 访问，对应 Java IdempotentRedisDAO：键 `idempotent:{key}`，值为空串，SET NX 带过期时间。
type RedisStore struct {
	client goredis.Cmdable
}

// NewRedisStore 创建 Redis 幂等存储。
func NewRedisStore(client goredis.Cmdable) *RedisStore {
	return &RedisStore{client: client}
}

// FormatKey 幂等键：idempotent:{key}。
func FormatKey(key string) string {
	return KeyPrefix + key
}

// SetIfAbsent 不存在才写入（SET NX PX），写入为 true，已存在为 false。
func (s *RedisStore) SetIfAbsent(ctx context.Context, key string, timeout time.Duration) (bool, error) {
	err := s.client.SetArgs(ctx, FormatKey(key), "", goredis.SetArgs{Mode: "NX", TTL: timeout}).Err()
	if errors.Is(err, goredis.Nil) {
		return false, nil
	}
	return err == nil, err
}

// Delete 删除幂等键。
func (s *RedisStore) Delete(ctx context.Context, key string) error {
	return s.client.Del(ctx, FormatKey(key)).Err()
}
