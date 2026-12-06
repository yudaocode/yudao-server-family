package provider

import (
	"context"
	"os"
	"testing"
	"time"

	goredis "github.com/redis/go-redis/v9"
)

// Redis 测试只连环境变量 YUDAO_TEST_REDIS_URL（如 redis://127.0.0.1:6379/15）给的实例，没有则跳过。
// 用例只写、删 social_auth_state:provider-test-* 键。
func testRedis(t *testing.T) *goredis.Client {
	t.Helper()
	raw := os.Getenv("YUDAO_TEST_REDIS_URL")
	if raw == "" {
		t.Skip("未设置 YUDAO_TEST_REDIS_URL，跳过 Redis state 测试")
	}
	opts, err := goredis.ParseURL(raw)
	if err != nil {
		t.Fatal(err)
	}
	rdb := goredis.NewClient(opts)
	t.Cleanup(func() { _ = rdb.Close() })
	return rdb
}

func TestRedisStateStoreCompareAndDelete(t *testing.T) {
	rdb := testRedis(t)
	ctx := context.Background()
	store := NewRedisStateStore(rdb)
	const state, binding = "provider-test-state-1", "1:2:20:7"
	key := StateKeyPrefix + state
	t.Cleanup(func() { rdb.Del(ctx, key) })

	if err := store.Save(ctx, state, binding); err != nil {
		t.Fatal(err)
	}
	if ttl := rdb.TTL(ctx, key).Val(); ttl <= 23*time.Hour || ttl > 24*time.Hour {
		t.Errorf("TTL = %v，期望 24 小时", ttl)
	}
	// 上下文不符：不通过也不消耗
	for _, other := range []string{"9:2:20:7", "1:3:20:7", "1:2:30:7", "1:2:20:8", ""} {
		ok, err := store.Consume(ctx, state, other)
		if err != nil || ok {
			t.Fatalf("%q: ok=%v err=%v", other, ok, err)
		}
	}
	if rdb.Exists(ctx, key).Val() != 1 {
		t.Fatal("不一致的请求不应消耗 state")
	}
	// 一致：通过并删除，只能用一次
	if ok, err := store.Consume(ctx, state, binding); err != nil || !ok {
		t.Fatalf("ok=%v err=%v", ok, err)
	}
	if ok, _ := store.Consume(ctx, state, binding); ok {
		t.Fatal("一个 state 只能用一次")
	}
	if rdb.Exists(ctx, key).Val() != 0 {
		t.Fatal("通过后应删除")
	}
	// 不存在
	if ok, err := store.Consume(ctx, "provider-test-missing", binding); err != nil || ok {
		t.Fatalf("ok=%v err=%v", ok, err)
	}
}

func TestRedisStateStoreConcurrentConsume(t *testing.T) {
	rdb := testRedis(t)
	ctx := context.Background()
	store := NewRedisStateStore(rdb)
	const state, binding = "provider-test-state-2", "1:2:20:7"
	t.Cleanup(func() { rdb.Del(ctx, StateKeyPrefix+state) })
	if err := store.Save(ctx, state, binding); err != nil {
		t.Fatal(err)
	}
	results := make(chan bool, 16)
	for i := 0; i < 16; i++ {
		go func() {
			ok, _ := store.Consume(ctx, state, binding)
			results <- ok
		}()
	}
	passed := 0
	for i := 0; i < 16; i++ {
		if <-results {
			passed++
		}
	}
	if passed != 1 {
		t.Errorf("并发消费通过 %d 次，期望 1", passed)
	}
}

func TestNewClientBuildsRedisStateStore(t *testing.T) {
	c := NewClient(Options{Redis: goredis.NewClient(&goredis.Options{Addr: "127.0.0.1:1"})})
	if _, ok := c.state.(*RedisStateStore); !ok {
		t.Error("Options.Redis 应创建 RedisStateStore")
	}
	if c := NewClient(Options{}); c.state != nil {
		t.Error("无 Redis 时 state 为 nil")
	}
}
