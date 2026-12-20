package tenant

import (
	"context"
	"testing"
	"time"
)

// TestPackageDeleteContextIgnoresRequestCancel 客户端断开（请求 ctx 取消）后套餐删除照常执行，只受自己的时限约束
// （e2e AccessLogTest.test_client_disconnect_logs_actual_result：n9 用请求 ctx 时服务日志为 context canceled）。
func TestPackageDeleteContextIgnoresRequestCancel(t *testing.T) {
	parent, cancelParent := context.WithCancel(context.Background())
	ctx, cancel := packageDeleteContext(parent)
	defer cancel()
	cancelParent()
	if err := ctx.Err(); err != nil {
		t.Fatalf("请求取消后删除的 ctx 不应结束: %v", err)
	}
	deadline, ok := ctx.Deadline()
	if !ok || time.Until(deadline) <= 50*time.Second || time.Until(deadline) > packageDeleteTimeout {
		t.Fatalf("时限 = %v, %v，应略长于 innodb_lock_wait_timeout 的 50 秒", deadline, ok)
	}
}
