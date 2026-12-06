// Package job system 模块的定时任务处理器，对应 Java module/system/job：TokenCleanJob、DemoJob。
package job

import (
	"context"
	"fmt"
	"log/slog"
	"strconv"
	"strings"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// 令牌清理的保留天数与每批删除条数（TokenCleanJob 的常量）。
const (
	tokenCleanRetainDay = 14
	tokenCleanLimit     = 100
)

// TokenCleaner 令牌清理（OAuth2TokenService 的两个清理方法）。
type TokenCleaner interface {
	CleanRefreshToken(ctx context.Context, exceedDay, deleteLimit int) (int, error)
	CleanAccessToken(ctx context.Context, exceedDay, deleteLimit int) (int, error)
}

// Handlers system 提供给调度器的处理器。
func Handlers(gdb *gorm.DB, tokens TokenCleaner) []fwjob.Handler {
	return []fwjob.Handler{tokenCleanJob{tokens: tokens}, demoJob{db: gdb}}
}

// tokenCleanJob TokenCleanJob：物理删除过期 14 天的刷新令牌与访问令牌（忽略租户）。
type tokenCleanJob struct{ tokens TokenCleaner }

func (tokenCleanJob) Name() string { return "tokenCleanJob" }

func (j tokenCleanJob) Execute(ctx context.Context, _ *string) (*string, error) {
	refreshCount, err := j.tokens.CleanRefreshToken(ctx, tokenCleanRetainDay, tokenCleanLimit)
	if err != nil {
		return nil, err
	}
	slog.Info(fmt.Sprintf("[execute][定时执行清理刷新令牌数量 (%d) 个]", refreshCount))
	accessCount, err := j.tokens.CleanAccessToken(ctx, tokenCleanRetainDay, tokenCleanLimit)
	if err != nil {
		return nil, err
	}
	slog.Info(fmt.Sprintf("[execute][定时执行清理访问令牌数量 (%d) 个]", accessCount))
	result := fmt.Sprintf("定时执行清理刷新令牌数量 %d 个，访问令牌数量 %d 个", refreshCount, accessCount)
	return &result, nil
}

// demoJob DemoJob（@TenantJob）：逐个租户统计用户数量，结果是「租户编号 → 用户数量：N」的 JSON 对象。
// 租户取全部未删除的（TenantServiceImpl#getTenantIdList，含停用与过期的），用户按租户、不套数据权限（调度线程
// 没有登录用户）。某个租户出错时该租户的值是错误文案；没有租户时返回 null（日志的结果不写）。
// 与 Java 的差异：各租户按编号升序依次执行（Java parallelStream 并行）；键的顺序按 ConcurrentHashMap 依次放入
// 后的遍历顺序（chm.go 模拟；Java 的桶内顺序取决于并行写入的先后，只有放入顺序相同时才一致）。
type demoJob struct{ db *gorm.DB }

func (demoJob) Name() string { return "demoJob" }

func (j demoJob) Execute(ctx context.Context, _ *string) (*string, error) {
	var tenantIDs []int64
	err := db.NotDeleted(j.db.WithContext(ctx).Table(model.TableTenant), model.TableTenant).Order("id").Pluck("id", &tenantIDs).Error
	if err != nil {
		return nil, err
	}
	if len(tenantIDs) == 0 {
		return nil, nil
	}
	results := make(map[int64]string, len(tenantIDs))
	for _, tenantID := range tenantIDs {
		var count int64
		q := tenant.Of(tenantID).Table(j.db.WithContext(ctx), model.TableUsers)
		if err := db.NotDeleted(q, model.TableUsers).Count(&count).Error; err != nil {
			slog.Error("[execute][租户执行 Job 发生异常", "tenantId", tenantID, "error", err)
			results[tenantID] = err.Error()
			continue
		}
		results[tenantID] = "用户数量：" + strconv.FormatInt(count, 10)
	}
	var out strings.Builder
	out.WriteByte('{')
	for i, tenantID := range concurrentHashMapOrder(tenantIDs) {
		if i > 0 {
			out.WriteByte(',')
		}
		out.WriteString(strconv.Quote(strconv.FormatInt(tenantID, 10)))
		out.WriteByte(':')
		out.WriteString(jsonString(results[tenantID]))
	}
	out.WriteByte('}')
	result := out.String()
	return &result, nil
}

// jsonString Jackson 写字符串：转义引号、反斜杠与控制字符（U+0000–U+001F）。
func jsonString(text string) string {
	var out strings.Builder
	out.WriteByte('"')
	for _, r := range text {
		switch {
		case r == '"':
			out.WriteString(`\"`)
		case r == '\\':
			out.WriteString(`\\`)
		case r == '\n':
			out.WriteString(`\n`)
		case r == '\r':
			out.WriteString(`\r`)
		case r == '\t':
			out.WriteString(`\t`)
		case r == '\b':
			out.WriteString(`\b`)
		case r == '\f':
			out.WriteString(`\f`)
		case r < 0x20:
			fmt.Fprintf(&out, `\u%04X`, r)
		default:
			out.WriteRune(r)
		}
	}
	out.WriteByte('"')
	return out.String()
}
