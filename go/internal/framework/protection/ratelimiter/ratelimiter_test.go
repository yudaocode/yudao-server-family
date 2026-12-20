package ratelimiter

import (
	"context"
	"errors"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	goredis "github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/protection"
)

// memoryStore 每个 Key 只数次数，不回收窗口：单测只看 Check 的流程。
type memoryStore struct {
	used     map[string]int
	lastKey  string
	interval int64
	err      error
}

func (m *memoryStore) TryAcquire(_ context.Context, key string, count int, intervalSeconds int64) (bool, error) {
	if m.err != nil {
		return false, m.err
	}
	m.lastKey, m.interval = key, intervalSeconds
	if m.used[key] >= count {
		return false, nil
	}
	m.used[key]++
	return true, nil
}

func TestCheckRejectsWith429(t *testing.T) {
	store := &memoryStore{used: map[string]int{}}
	limiter := New(store)
	key := protection.KeyContext{Method: "m", Args: []any{"a"}}
	options := Options{Count: 2, Window: 90 * time.Second}
	for range 2 {
		if err := limiter.Check(context.Background(), options, key); err != nil {
			t.Fatal(err)
		}
	}
	err := limiter.Check(context.Background(), options, key)
	var service *exception.ServiceError
	if !errors.As(err, &service) || service.Code != 429 || service.Msg != "请求过于频繁，请稍后重试" {
		t.Fatalf("第 3 次应 429: %v", err)
	}
	if store.interval != 90 || store.lastKey != protection.MD5("ma") {
		t.Fatalf("窗口秒数、默认 Key: %d %s", store.interval, store.lastKey)
	}
	// 空白文案用默认文案，非空白原样
	err = limiter.Check(context.Background(), Options{Count: 2, Window: 90 * time.Second, Message: " \t"}, key)
	if !errors.As(err, &service) || service.Msg != exception.TooManyRequests.Msg {
		t.Fatalf("空白文案: %v", err)
	}
	err = limiter.Check(context.Background(), Options{Count: 2, Window: 90 * time.Second, Message: "慢点"}, key)
	if !errors.As(err, &service) || service.Msg != "慢点" {
		t.Fatalf("自定义文案: %v", err)
	}
}

func TestCheckOptions(t *testing.T) {
	store := &memoryStore{used: map[string]int{}}
	limiter := New(store)
	key := protection.KeyContext{Method: "m"}
	// 默认每 1 秒 100 次；窗口按整秒舍去
	if err := limiter.Check(context.Background(), Options{}, key); err != nil || store.interval != 1 {
		t.Fatalf("默认窗口: %v %d", err, store.interval)
	}
	if err := limiter.Check(context.Background(), Options{Window: 2500 * time.Millisecond}, key); err != nil || store.interval != 2 {
		t.Fatalf("舍去不足 1 秒: %v %d", err, store.interval)
	}
	for _, bad := range []Options{{Window: 999 * time.Millisecond}, {Count: -1}} {
		err := limiter.Check(context.Background(), bad, key)
		var service *exception.ServiceError
		if err == nil || errors.As(err, &service) {
			t.Fatalf("%+v 应为配置错误: %v", bad, err)
		}
	}
	store.err = errors.New("redis down")
	if err := limiter.Check(context.Background(), Options{}, key); err == nil || !strings.Contains(err.Error(), "redis down") {
		t.Fatalf("存储失败应返回错误: %v", err)
	}
}

func TestKeyResolvers(t *testing.T) {
	id, userType, ip := int64(5), 2, "10.0.0.9"
	key := protection.KeyContext{Method: "m", Args: []any{1, nil}, LoginUserID: &id, LoginUserType: &userType, ClientIP: &ip}
	cases := map[string]struct {
		resolver KeyResolver
		want     string
	}{
		"default":  {DefaultKeyResolver, protection.MD5("m1,")},
		"user":     {UserKeyResolver, protection.MD5("m1,52")},
		"clientIp": {ClientIPKeyResolver, protection.MD5("m1,10.0.0.9")},
		"node":     {ServerNodeKeyResolverOf("1.2.3.4@99"), protection.MD5("m1,1.2.3.4@99")},
		"expression": {ExpressionKeyResolver(func(args []any, keyArg string) string {
			return keyArg + ":" + protection.JoinArgs(args[:1])
		}), "#mobile:1"},
	}
	for name, tc := range cases {
		if got := tc.resolver.Resolve(key, Options{KeyArg: "#mobile"}); got != tc.want {
			t.Errorf("%s: %s, want %s", name, got, tc.want)
		}
	}
	if !strings.HasSuffix(currentNode(), "@"+strconv.Itoa(os.Getpid())) {
		t.Errorf("节点标识应为 地址@进程号: %s", currentNode())
	}
}

// Redis 测试只连环境变量 YUDAO_TEST_REDIS_URL 给的独立实例，没有则跳过；只写、删 rate_limiter:go-test-* 键。
func testRedis(t *testing.T) *goredis.Client {
	t.Helper()
	raw := os.Getenv("YUDAO_TEST_REDIS_URL")
	if raw == "" {
		t.Skip("未设置 YUDAO_TEST_REDIS_URL，跳过 Redis 限流测试")
	}
	opts, err := goredis.ParseURL(raw)
	if err != nil {
		t.Fatal(err)
	}
	rdb := goredis.NewClient(opts)
	t.Cleanup(func() { _ = rdb.Close() })
	return rdb
}

func TestRedisStoreWindow(t *testing.T) {
	rdb := testRedis(t)
	ctx := context.Background()
	store := NewRedisStore(rdb)
	const key, shortKey = "go-test-window", "go-test-short"
	name, shortName := FormatKey(key), FormatKey(shortKey)
	cleanup := func() {
		rdb.Del(ctx, name, suffixName(name, "value"), suffixName(name, "permits"),
			shortName, suffixName(shortName, "value"), suffixName(shortName, "permits"))
	}
	cleanup()
	t.Cleanup(cleanup)

	for i := range 2 {
		if ok, err := store.TryAcquire(ctx, key, 2, 60); err != nil || !ok {
			t.Fatalf("第 %d 次应放行: %v %v", i+1, ok, err)
		}
	}
	if ok, err := store.TryAcquire(ctx, key, 2, 60); err != nil || ok {
		t.Fatalf("窗口内第 3 次应限流: %v %v", ok, err)
	}
	// Redisson 的数据结构：配置 Hash、额度、许可 ZSET，三者同一过期时间
	config := rdb.HGetAll(ctx, name).Val()
	if config["rate"] != "2" || config["interval"] != "60000" || config["type"] != "0" {
		t.Fatalf("配置键: %v", config)
	}
	if rdb.ZCard(ctx, suffixName(name, "permits")).Val() != 2 || rdb.Get(ctx, suffixName(name, "value")).Val() != "0" {
		t.Fatal("额度、许可与 Redisson 不一致")
	}
	if ttl := rdb.PTTL(ctx, suffixName(name, "permits")).Val(); ttl <= 0 || ttl > time.Minute {
		t.Fatalf("许可键过期时间: %v", ttl)
	}
	// 窗口过去后恢复
	if ok, err := store.TryAcquire(ctx, shortKey, 1, 1); err != nil || !ok {
		t.Fatalf("短窗口第 1 次应放行: %v %v", ok, err)
	}
	time.Sleep(1100 * time.Millisecond)
	if ok, err := store.TryAcquire(ctx, shortKey, 1, 1); err != nil || !ok {
		t.Fatalf("窗口过后应放行: %v %v", ok, err)
	}
	// 配置变化：按 setRate 重建，额度清空
	if ok, err := store.TryAcquire(ctx, key, 1, 60); err != nil || !ok {
		t.Fatalf("配置变化后应重新计数: %v %v", ok, err)
	}
	if ok, _ := store.TryAcquire(ctx, key, 1, 60); ok {
		t.Fatal("新配置每 60 秒 1 次，第 2 次应限流")
	}
	if config := rdb.HGetAll(ctx, name).Val(); config["rate"] != "1" || config["interval"] != "60000" {
		t.Fatalf("新配置: %v", config)
	}
}
