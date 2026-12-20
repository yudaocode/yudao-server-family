// Package idempotent 幂等，对应 Java yudao-spring-boot-starter-protection 的 idempotent（@Idempotent + IdempotentAspect）。
//
// Go 没有 AOP，由处理函数把业务逻辑包一层：
//
//	result, err := idempotent.Run(ctx, guard, idempotent.Options{Timeout: 5 * time.Second},
//		protection.FromGin(c, "system.UserController.create", req),
//		func() (int64, error) { return service.Create(ctx, req) })
//
// 流程与 Java 一致：解析 Key，SET NX 加锁；已存在返回 ServiceError(900, 选项文案)；成功则执行业务，
// 返回错误或 panic 且 DeleteKeyWhenError 为 true 时删除 Key 再原样返回（panic 继续向上抛）。成功不删 Key，到期自然失效。
package idempotent

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/protection"
)

// DefaultTimeout 注解默认的幂等超时：1 秒。
const DefaultTimeout = time.Second

// Options 对应 @Idempotent 的各属性；零值字段取注解默认值。
type Options struct {
	// Timeout 幂等超时（Java timeout + timeUnit），默认 1 秒；超过它请求还是会进来。按毫秒计，至少 1 毫秒。
	Timeout time.Duration
	// Message 正在执行中的提示，为空时用 REPEATED_REQUESTS 的文案（与注解默认值相同）。
	Message string
	// KeyResolver Key 解析器，默认 DefaultKeyResolver（全局级别）。
	KeyResolver KeyResolver
	// KeyArg 传给表达式解析器的参数。
	KeyArg string
	// KeepKeyOnError 为 true 时业务失败也保留 Key（Java deleteKeyWhenException = false）；默认失败即删除，避免下次请求无法执行。
	KeepKeyOnError bool
}

func (o Options) normalized() (Options, error) {
	if o.Timeout == 0 {
		o.Timeout = DefaultTimeout
	}
	if o.Message == "" {
		o.Message = exception.RepeatedRequests.Msg
	}
	if o.KeyResolver == nil {
		o.KeyResolver = DefaultKeyResolver
	}
	if o.Timeout < time.Millisecond {
		return o, errors.New("幂等超时时间必须至少 1 毫秒")
	}
	return o, nil
}

// KeyResolver 对应 Java IdempotentKeyResolver。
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

// ExpressionKeyResolver 自定义表达式级别。
//
// 与 Java 的差异：Java 用 SpEL 解析 keyArg；Go 改为传入函数，收到方法实参与 Options.KeyArg，返回值直接作为 Key（不取 MD5）。
func ExpressionKeyResolver(expression func(args []any, keyArg string) string) KeyResolver {
	return KeyResolverFunc(func(key protection.KeyContext, options Options) string {
		return expression(key.Args, options.KeyArg)
	})
}

// Store 幂等的存储，对应 IdempotentRedisDAO。
type Store interface {
	SetIfAbsent(ctx context.Context, key string, timeout time.Duration) (bool, error)
	Delete(ctx context.Context, key string) error
}

// Guard 幂等检查，对应 IdempotentAspect。
type Guard struct {
	store Store
}

// New 创建幂等检查。
func New(store Store) *Guard {
	return &Guard{store: store}
}

// Run 加锁后执行 body。重复请求返回 ServiceError(900)；选项不合法或存储失败返回普通错误（按系统异常），body 不执行。
func Run[T any](ctx context.Context, guard *Guard, options Options, key protection.KeyContext, body func() (T, error)) (result T, err error) {
	options, err = options.normalized()
	if err != nil {
		return result, err
	}
	resolved := options.KeyResolver.Resolve(key, options)
	// 1. 锁定 Key
	ok, err := guard.store.SetIfAbsent(ctx, resolved, options.Timeout)
	if err != nil {
		return result, fmt.Errorf("幂等加锁失败: %w", err)
	}
	if !ok {
		// 只记方法，不记参数：参数可能很长或含敏感输入
		slog.Info("[aroundPointCut] 存在重复请求", "method", key.Method)
		return result, exception.Of(exception.RepeatedRequests.Code, options.Message)
	}
	// 2. 执行逻辑；3. 失败（含 panic）时删除 Key（参考美团 GTIS 思路）
	succeeded := false
	defer func() {
		if !succeeded && !options.KeepKeyOnError {
			guard.deleteQuietly(context.WithoutCancel(ctx), resolved)
		}
	}()
	result, err = body()
	succeeded = err == nil
	return result, err
}

// deleteQuietly 与 Java 的差异：删除 Key 失败（Redis 故障）只记日志，不覆盖业务错误。
func (g *Guard) deleteQuietly(ctx context.Context, key string) {
	if err := g.store.Delete(ctx, key); err != nil {
		slog.Warn("[aroundPointCut] 删除幂等 Key 失败", "error", err)
	}
}
