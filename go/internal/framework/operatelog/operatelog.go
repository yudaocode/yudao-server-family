// Package operatelog 操作日志的数据与字段差异，对应 Java `@LogRecord`（mzt-biz-log 3.0.6）、`@DiffLogField` 与
// yudao LogRecordServiceImpl。
//
// 业务 service 在事务内只生成 Record，最外层 service 确认提交成功后再交给 Writer 写入；回滚时不写
// （go/AGENTS.md 第 7 节）。写入失败只记日志，不影响已提交的业务结果。
//
// 差异文案取 mzt-biz-log 的默认模板（项目没有覆盖 `mzt.log.record`）：
//   - 修改：`【字段】从【旧】修改为【新】`；旧值为空：`【字段】从【空】修改为【新】`；新值为空：`删除了【字段】：【旧】`；
//   - 集合：`【字段】添加了【a，b】`、`【字段】删除了【x】`、`【字段】添加了【a】删除了【x】`；
//   - 字段之间用 `；` 分隔，字段顺序按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历）。
package operatelog

import (
	"context"
	"log/slog"
	"sort"
	"strings"
)

// Record 一条待写入的操作日志中由 @LogRecord 决定的部分。
type Record struct {
	Type    string
	SubType string
	BizID   int64
	Action  string
	Extra   string
}

// Request 操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields）。
type Request struct {
	// UserID、UserType 登录用户；匿名时 UserID 为 0。
	UserID    int64
	UserType  int
	Method    string
	URL       string
	UserIP    string
	UserAgent string
}

// Operator 审计字段 creator、updater 的值（登录用户编号），匿名时为 nil。
func (r Request) Operator() *int64 {
	if r.UserID == 0 {
		return nil
	}
	id := r.UserID
	return &id
}

// Writer 写入操作日志，由 system 的操作日志服务实现。
type Writer interface {
	CreateOperateLogs(ctx context.Context, tenantID int64, request Request, records []Record) error
}

// Dispatch 提交成功后写入操作日志：使用不随请求取消的 context，失败只记日志。匿名请求（如免登录的找回密码）不写：
// Java LogRecordServiceImpl#fillUserFields 留空 userId，异步写入违反 user_id 的 NOT NULL 而失败，不留记录。
func Dispatch(ctx context.Context, writer Writer, tenantID int64, request Request, records ...Record) {
	if writer == nil || len(records) == 0 || request.UserID == 0 {
		return
	}
	if err := writer.CreateOperateLogs(context.WithoutCancel(ctx), tenantID, request, records); err != nil {
		slog.Error("写入操作日志失败", "url", request.URL, "count", len(records), "error", err)
	}
}

type entry struct {
	property string
	name     string
	scalar   bool
	old, new *string
	oldShown string
	newShown string
	added    []string
	removed  []string
}

// Diff 字段差异的收集器。
type Diff struct {
	entries []entry
}

// Scalar 普通字段：old、new 是原始值（用于比较），按原样显示；nil 表示 null。
func (d *Diff) Scalar(property, name string, old, new *string) *Diff {
	return d.ScalarShown(property, name, old, new, deref(old), deref(new))
}

// ScalarShown 带解析函数的字段（如部门编号显示为部门名）：比较原始值，显示解析后的值。
func (d *Diff) ScalarShown(property, name string, old, new *string, oldShown, newShown string) *Diff {
	d.entries = append(d.entries, entry{property: property, name: name, scalar: true, old: old, new: new, oldShown: oldShown, newShown: newShown})
	return d
}

// Set 集合字段：added、removed 是已解析的显示值。
func (d *Diff) Set(property, name string, added, removed []string) *Diff {
	d.entries = append(d.entries, entry{property: property, name: name, added: added, removed: removed})
	return d
}

// String 生成差异文案，没有变化时为空串。
func (d *Diff) String() string {
	entries := append([]entry(nil), d.entries...)
	sort.SliceStable(entries, func(i, j int) bool { return entries[i].property < entries[j].property })
	var parts []string
	for _, e := range entries {
		if e.scalar {
			switch {
			case equal(e.old, e.new):
			case e.old == nil:
				parts = append(parts, "【"+e.name+"】从【空】修改为【"+e.newShown+"】")
			case e.new == nil:
				parts = append(parts, "删除了【"+e.name+"】：【"+e.oldShown+"】")
			default:
				parts = append(parts, "【"+e.name+"】从【"+e.oldShown+"】修改为【"+e.newShown+"】")
			}
			continue
		}
		// LogRecordProperties#formatList 按拼好的文本判断是否为空（解析后都是空串的元素拼出来仍可能为空）
		added, removed := listContent(e.added), listContent(e.removed)
		switch {
		case added != "" && removed != "":
			parts = append(parts, "【"+e.name+"】添加了【"+added+"】删除了【"+removed+"】")
		case added != "":
			parts = append(parts, "【"+e.name+"】添加了【"+added+"】")
		case removed != "":
			parts = append(parts, "【"+e.name+"】删除了【"+removed+"】")
		}
	}
	return strings.Join(parts, "；")
}

// listContent DefaultDiffItemsToLogContentService#listToContent：元素后各接一个 `，`，再去掉末尾的一个。
func listContent(items []string) string {
	var builder strings.Builder
	for _, item := range items {
		builder.WriteString(item)
		builder.WriteString("，")
	}
	return strings.TrimSuffix(builder.String(), "，")
}

func equal(a, b *string) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

func deref(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}
