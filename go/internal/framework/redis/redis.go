// Package redis 建立 go-redis 连接，并把 Redis 适配成验证码存储。
package redis

import (
	"context"
	"errors"
	"fmt"
	"time"

	goredis "github.com/redis/go-redis/v9"
)

// Open 按 `redis://[:密码@]主机:端口/库号` 建立客户端并 PING 一次。
func Open(ctx context.Context, rawURL string) (*goredis.Client, error) {
	options, err := goredis.ParseURL(rawURL)
	if err != nil {
		return nil, fmt.Errorf("Redis 地址格式不正确: %w", err)
	}
	client := goredis.NewClient(options)
	pingCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if err := client.Ping(pingCtx).Err(); err != nil {
		_ = client.Close()
		return nil, fmt.Errorf("连接 Redis 失败: %w", err)
	}
	return client, nil
}

// CaptchaStore 实现 captcha.Store：SET EX、GETDEL、DEL。
type CaptchaStore struct {
	client *goredis.Client
}

// NewCaptchaStore 用已有客户端构造验证码存储。
func NewCaptchaStore(client *goredis.Client) *CaptchaStore {
	return &CaptchaStore{client: client}
}

func (s *CaptchaStore) Set(ctx context.Context, key, value string, ttl time.Duration) error {
	return s.client.Set(ctx, key, value, ttl).Err()
}

func (s *CaptchaStore) Take(ctx context.Context, key string) (string, bool, error) {
	value, err := s.client.GetDel(ctx, key).Result()
	if errors.Is(err, goredis.Nil) {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	return value, true, nil
}

func (s *CaptchaStore) Delete(ctx context.Context, key string) (bool, error) {
	count, err := s.client.Del(ctx, key).Result()
	if err != nil {
		return false, err
	}
	return count > 0, nil
}
