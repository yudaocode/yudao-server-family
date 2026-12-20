package idempotent

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	goredis "github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/protection"
)

type memoryStore struct {
	keys    map[string]time.Duration
	deleted []string
	setErr  error
	delErr  error
}

func (m *memoryStore) SetIfAbsent(_ context.Context, key string, timeout time.Duration) (bool, error) {
	if m.setErr != nil {
		return false, m.setErr
	}
	if _, ok := m.keys[key]; ok {
		return false, nil
	}
	m.keys[key] = timeout
	return true, nil
}

func (m *memoryStore) Delete(_ context.Context, key string) error {
	m.deleted = append(m.deleted, key)
	delete(m.keys, key)
	return m.delErr
}

func newStore() *memoryStore { return &memoryStore{keys: map[string]time.Duration{}} }

func TestRunRejectsRepeatedWith900(t *testing.T) {
	store := newStore()
	guard := New(store)
	key := protection.KeyContext{Method: "m", Args: []any{1}}
	got, err := Run(context.Background(), guard, Options{}, key, func() (int, error) { return 7, nil })
	if err != nil || got != 7 {
		t.Fatalf("首次应执行: %v %v", got, err)
	}
	if store.keys[protection.MD5("m1")] != time.Second {
		t.Fatalf("默认 Key 与 1 秒超时: %v", store.keys)
	}
	called := false
	_, err = Run(context.Background(), guard, Options{}, key, func() (int, error) { called = true; return 0, nil })
	var service *exception.ServiceError
	if !errors.As(err, &service) || service.Code != 900 || service.Msg != "重复请求，请稍后重试" || called {
		t.Fatalf("重复请求应 900 且不执行: %v %v", err, called)
	}
	_, err = Run(context.Background(), guard, Options{Message: "别急"}, key, func() (int, error) { return 0, nil })
	if !errors.As(err, &service) || service.Msg != "别急" {
		t.Fatalf("自定义文案: %v", err)
	}
	// 成功不删 Key
	if len(store.deleted) != 0 {
		t.Fatalf("成功执行不应删除 Key: %v", store.deleted)
	}
}

func TestRunDeletesKeyOnError(t *testing.T) {
	store := newStore()
	guard := New(store)
	key := protection.KeyContext{Method: "m"}
	boom := errors.New("boom")
	if _, err := Run(context.Background(), guard, Options{}, key, func() (int, error) { return 0, boom }); !errors.Is(err, boom) {
		t.Fatalf("业务错误应原样返回: %v", err)
	}
	if len(store.deleted) != 1 || len(store.keys) != 0 {
		t.Fatalf("失败应删除 Key: %v %v", store.deleted, store.keys)
	}
	// 保留 Key（deleteKeyWhenException = false）
	if _, err := Run(context.Background(), guard, Options{KeepKeyOnError: true}, key, func() (int, error) { return 0, boom }); !errors.Is(err, boom) {
		t.Fatal(err)
	}
	if len(store.keys) != 1 {
		t.Fatalf("KeepKeyOnError 应保留 Key: %v", store.keys)
	}
	// panic 同样删 Key 并继续抛出；删除失败不覆盖原错误
	delete(store.keys, protection.MD5("m"))
	store.delErr = errors.New("redis down")
	func() {
		defer func() {
			if recover() != "kaboom" {
				t.Fatal("panic 应继续向上抛")
			}
		}()
		_, _ = Run(context.Background(), guard, Options{}, key, func() (int, error) { panic("kaboom") })
	}()
	if len(store.keys) != 0 || len(store.deleted) != 2 {
		t.Fatalf("panic 后应删除 Key: %v %v", store.deleted, store.keys)
	}
}

func TestRunOptionsAndStoreErrors(t *testing.T) {
	store := newStore()
	guard := New(store)
	key := protection.KeyContext{Method: "m"}
	called := false
	body := func() (int, error) { called = true; return 0, nil }
	var service *exception.ServiceError
	if _, err := Run(context.Background(), guard, Options{Timeout: time.Microsecond}, key, body); err == nil || errors.As(err, &service) || called {
		t.Fatalf("不足 1 毫秒应为配置错误: %v", err)
	}
	store.setErr = errors.New("redis down")
	if _, err := Run(context.Background(), guard, Options{}, key, body); err == nil || called {
		t.Fatalf("加锁失败应返回错误且不执行: %v", err)
	}
	id, userType := int64(3), 1
	user := protection.KeyContext{Method: "m", Args: []any{"x"}, LoginUserID: &id, LoginUserType: &userType}
	if got := UserKeyResolver.Resolve(user, Options{}); got != protection.MD5("mx31") {
		t.Fatal(got)
	}
	expression := ExpressionKeyResolver(func(args []any, keyArg string) string { return keyArg + protection.JoinArgs(args) })
	if got := expression.Resolve(user, Options{KeyArg: "#id:"}); got != "#id:x" {
		t.Fatal(got)
	}
}

// Redis 测试只连环境变量 YUDAO_TEST_REDIS_URL 给的独立实例，没有则跳过；只写、删 idempotent:go-test-* 键。
func TestRedisStore(t *testing.T) {
	raw := os.Getenv("YUDAO_TEST_REDIS_URL")
	if raw == "" {
		t.Skip("未设置 YUDAO_TEST_REDIS_URL，跳过 Redis 幂等测试")
	}
	opts, err := goredis.ParseURL(raw)
	if err != nil {
		t.Fatal(err)
	}
	rdb := goredis.NewClient(opts)
	t.Cleanup(func() { _ = rdb.Close() })
	ctx := context.Background()
	store := NewRedisStore(rdb)
	const key = "go-test-key"
	rdb.Del(ctx, FormatKey(key))
	t.Cleanup(func() { rdb.Del(ctx, FormatKey(key)) })

	if ok, err := store.SetIfAbsent(ctx, key, 1500*time.Millisecond); err != nil || !ok {
		t.Fatalf("首次应写入: %v %v", ok, err)
	}
	if ok, err := store.SetIfAbsent(ctx, key, time.Second); err != nil || ok {
		t.Fatalf("已存在应失败: %v %v", ok, err)
	}
	if v := rdb.Get(ctx, FormatKey(key)).Val(); v != "" {
		t.Fatalf("值应为空串: %q", v)
	}
	if ttl := rdb.PTTL(ctx, FormatKey(key)).Val(); ttl <= 0 || ttl > 1500*time.Millisecond {
		t.Fatalf("毫秒级过期时间: %v", ttl)
	}
	if err := store.Delete(ctx, key); err != nil {
		t.Fatal(err)
	}
	if ok, _ := store.SetIfAbsent(ctx, key, time.Second); !ok {
		t.Fatal("删除后应能再写入")
	}
}
