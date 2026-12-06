package job

import (
	"context"
	"fmt"
	"log/slog"

	fwjob "yudao-server-family/go/internal/framework/job"
)

// 清理任务的保留天数与每批删除条数（Java JobLogCleanJob、AccessLogCleanJob、ErrorLogCleanJob 的常量）。
const (
	cleanRetainDay = 14
	cleanLimit     = 100
)

// cleanHandler 清理类处理器：执行时调用 clean，结果文案照 Java 的 String.format。处理器忽略租户（@TenantIgnore）。
type cleanHandler struct {
	name  string
	label string
	clean func(ctx context.Context, exceedDay, deleteLimit int) (int, error)
}

func (h cleanHandler) Name() string { return h.name }

func (h cleanHandler) Execute(ctx context.Context, _ *string) (*string, error) {
	count, err := h.clean(ctx, cleanRetainDay, cleanLimit)
	if err != nil {
		return nil, err
	}
	slog.Info(fmt.Sprintf("[execute][定时执行清理%s数量 (%d) 个]", h.label, count))
	result := fmt.Sprintf("定时执行清理%s数量 %d 个", h.label, count)
	return &result, nil
}

// CleanHandlers infra 自带的三个清理任务：jobLogCleanJob、accessLogCleanJob、errorLogCleanJob。
func CleanHandlers(logs *LogService, cleanAccessLog, cleanErrorLog func(ctx context.Context, exceedDay, deleteLimit int) (int, error)) []fwjob.Handler {
	return []fwjob.Handler{
		cleanHandler{name: "jobLogCleanJob", label: "定时任务日志", clean: logs.CleanJobLog},
		cleanHandler{name: "accessLogCleanJob", label: "访问日志", clean: cleanAccessLog},
		cleanHandler{name: "errorLogCleanJob", label: "错误日志", clean: cleanErrorLog},
	}
}
