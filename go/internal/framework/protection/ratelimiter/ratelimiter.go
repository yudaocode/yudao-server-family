// Package ratelimiter 限流，对应 Java yudao-spring-boot-starter-protection 的 ratelimiter（@RateLimiter + RateLimiterAspect）。
//
// Go 没有 AOP，由处理函数在业务逻辑之前显式检查：
//
//	if err := limiter.Check(ctx, ratelimiter.Options{Window: time.Minute, Count: 6,
//		KeyResolver: ratelimiter.ExpressionKeyResolver(func(args []any, _ string) string { ... })},
//		protection.FromGin(c, "system.AuthController.sendSmsCode", req)); err != nil {
//		web.Fail(c, err)
//		return
//	}
//
// 解析 Key 后取 1 个许可，拿不到返回 ServiceError(429, 选项文案；为空白时用 TOO_MANY_REQUESTS 的文案)。
package ratelimiter

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"strings"
	"sync"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/protection"
)

// 注解的默认值：每 1 秒 100 次。
const (
	DefaultWindow = time.Second
	DefaultCount  = 100
)

// Options 对应 @RateLimiter 的各属性；零值字段取注解默认值。
type Options struct {
	// Window 限流窗口（Java time + timeUnit），默认 1 秒；按整秒计，与 Java toSeconds 一样舍去不足 1 秒的部分，至少 1 秒。
	Window time.Duration
	// Count 窗口内允许的次数，默认 100。
	Count int
	// Message 请求过快的提示，为空白时用 TOO_MANY_REQUESTS 的文案（StrUtil.blankToDefault）。
	Message string
	// KeyResolver Key 解析器，默认 DefaultKeyResolver（全局级别）。
	KeyResolver KeyResolver
	// KeyArg 传给表达式解析器的参数。
	KeyArg string
}

func (o Options) normalized() (Options, error) {
	if o.Window == 0 {
		o.Window = DefaultWindow
	}
	if o.Count == 0 {
		o.Count = DefaultCount
	}
	if o.KeyResolver == nil {
		o.KeyResolver = DefaultKeyResolver
	}
	if o.Window < time.Second {
		return o, errors.New("限流窗口必须至少 1 秒")
	}
	if o.Count < 1 {
		return o, errors.New("限流次数必须至少 1")
	}
	return o, nil
}

// intervalSeconds 窗口秒数（Java timeUnit.toSeconds(time)）。
func (o Options) intervalSeconds() int64 {
	return int64(o.Window / time.Second)
}

// KeyResolver 对应 Java RateLimiterKeyResolver。
type KeyResolver interface {
	Resolve(key protection.KeyContext, options Options) string
}

// KeyResolverFunc 函数形式的 KeyResolver。
type KeyResolverFunc func(key protection.KeyContext, options Options) string

// Resolve 调用函数本身。
func (f KeyResolverFunc) Resolve(key protection.KeyContext, options Options) string {
	return f(key, options)
}

// DefaultKeyResolver 全局级别：MD5(方法 + 参数)。
var DefaultKeyResolver KeyResolver = KeyResolverFunc(func(key protection.KeyContext, _ Options) string {
	return protection.MD5(key.Method + protection.JoinArgs(key.Args))
})

// UserKeyResolver 用户级别：MD5(方法 + 参数 + 用户编号 + 用户类型)，未登录时拼 null。
var UserKeyResolver KeyResolver = KeyResolverFunc(func(key protection.KeyContext, _ Options) string {
	return protection.MD5(key.Method + protection.JoinArgs(key.Args) + key.UserPart())
})

// ClientIPKeyResolver IP 级别：MD5(方法 + 参数 + 客户端 IP)，没有请求时拼 null。
var ClientIPKeyResolver KeyResolver = KeyResolverFunc(func(key protection.KeyContext, _ Options) string {
	return protection.MD5(key.Method + protection.JoinArgs(key.Args) + key.ClientIPPart())
})

// ServerNodeKeyResolver 节点级别：MD5(方法 + 参数 + `主机地址@进程号`)。
var ServerNodeKeyResolver KeyResolver = ServerNodeKeyResolverOf("")

// ServerNodeKeyResolverOf 指定节点标识的节点级别解析器，空串时取本机主机地址与进程号（Java Hutool SystemUtil）。
func ServerNodeKeyResolverOf(node string) KeyResolver {
	return KeyResolverFunc(func(key protection.KeyContext, _ Options) string {
		current := node
		if current == "" {
			current = currentNode()
		}
		return protection.MD5(key.Method + protection.JoinArgs(key.Args) + current)
	})
}

var currentNode = sync.OnceValue(func() string {
	return fmt.Sprintf("%s@%d", protection.HostAddress(), os.Getpid())
})

// ExpressionKeyResolver 自定义表达式级别。
//
// 与 Java 的差异：Java 用 SpEL 解析 keyArg（变量是方法形参名）；Go 不内置表达式引擎，改为传入函数，
// 函数收到方法实参与 Options.KeyArg，返回值直接作为 Key（不取 MD5，与 Java 一致）。
func ExpressionKeyResolver(expression func(args []any, keyArg string) string) KeyResolver {
	return KeyResolverFunc(func(key protection.KeyContext, options Options) string {
		return expression(key.Args, options.KeyArg)
	})
}

// Store 限流的存储，对应 RateLimiterRedisDAO#tryAcquire。
type Store interface {
	TryAcquire(ctx context.Context, key string, count int, intervalSeconds int64) (bool, error)
}

// Limiter 限流检查，对应 RateLimiterAspect。
type Limiter struct {
	store Store
}

// New 创建限流检查。
func New(store Store) *Limiter {
	return &Limiter{store: store}
}

// Check 解析 Key 并取 1 个许可；被限流返回 ServiceError(429)，选项不合法或存储失败返回普通错误（按系统异常）。
func (l *Limiter) Check(ctx context.Context, options Options, key protection.KeyContext) error {
	options, err := options.normalized()
	if err != nil {
		return err
	}
	resolved := options.KeyResolver.Resolve(key, options)
	ok, err := l.store.TryAcquire(ctx, resolved, options.Count, options.intervalSeconds())
	if err != nil {
		return fmt.Errorf("限流取许可失败: %w", err)
	}
	if ok {
		return nil
	}
	// 只记方法，不记参数：参数可能很长或含敏感输入
	slog.Info("[beforePointCut] 请求过于频繁", "method", key.Method)
	message := options.Message
	if strings.TrimSpace(message) == "" {
		message = exception.TooManyRequests.Msg
	}
	return exception.Of(exception.TooManyRequests.Code, message)
}
