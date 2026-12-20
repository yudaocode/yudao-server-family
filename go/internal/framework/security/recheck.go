package security

import (
	"context"
	"errors"
	"log/slog"
	"sync"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
)

// 推送连接的凭据复核（与 Java 的差异，家族做法，同 .NET PushCredentialRecheckService 与 PHP 网关）：WebSocket 与 SSE
// 每隔复核间隔用建连时的令牌重新校验，令牌失效（登出、过期、被删除）时 WebSocket 以 4401 TOKEN_INVALID 关闭、SSE 发
// close TOKEN_INVALID 后结束；复核时数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时认证，SSE 只在
// 心跳时按建连令牌的过期时间关闭。只复核令牌，不查用户是否停用。

// DefaultRecheckInterval 复核间隔的默认值（YUDAO_PUSH_RECHECK_INTERVAL 未设置时）。
const DefaultRecheckInterval = 25 * time.Second

// recheckTimeout 复核单个令牌的时限。
const recheckTimeout = 10 * time.Second

// TokenCheck 复核一个令牌：仍有效为 true；失效为 false；复核出错（数据库、Redis 故障）返回错误，调用方保留连接。
type TokenCheck func(ctx context.Context, token string) (bool, error)

// BackendTokenCheck 用 Backend.CheckAccessToken 复核（访问令牌查不到时按刷新令牌，同握手时的认证）：返回
// *exception.ServiceError（令牌不存在、已过期）为失效，其它错误照返回。
func BackendTokenCheck(backend Backend) TokenCheck {
	return func(ctx context.Context, token string) (bool, error) {
		ctx, cancel := context.WithTimeout(ctx, recheckTimeout)
		defer cancel()
		_, err := backend.CheckAccessToken(ctx, token)
		var service *exception.ServiceError
		switch {
		case err == nil:
			return true, nil
		case errors.As(err, &service):
			return false, nil
		}
		return false, err
	}
}

// TokenStillValid 按 check 复核 token：出错时记警告、按有效处理（保留连接）。kind、id 只用于日志。
func TokenStillValid(ctx context.Context, check TokenCheck, token, kind, id string) bool {
	valid, err := check(ctx, token)
	if err != nil {
		if ctx.Err() == nil {
			slog.Warn("复核推送连接的令牌失败，保留连接", "kind", kind, "connection", id, "error", err)
		}
		return true
	}
	return valid
}

// Rechecker 按固定间隔（上一轮结束后再计时）执行一轮复核；Stop 取消进行中的复核并等循环退出。
type Rechecker struct {
	cancel context.CancelFunc
	done   chan struct{}
	once   sync.Once
}

// StartRechecker 启动复核循环。
func StartRechecker(interval time.Duration, round func(ctx context.Context)) *Rechecker {
	ctx, cancel := context.WithCancel(context.Background())
	r := &Rechecker{cancel: cancel, done: make(chan struct{})}
	go func() {
		defer close(r.done)
		timer := time.NewTimer(interval)
		defer timer.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-timer.C:
				round(ctx)
				timer.Reset(interval)
			}
		}
	}()
	return r
}

// Stop 停止复核循环；nil 与重复调用不报错。
func (r *Rechecker) Stop() {
	if r == nil {
		return
	}
	r.once.Do(r.cancel)
	<-r.done
}
