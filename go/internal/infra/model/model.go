// Package model 是 infra 模块共用的表结构，字段与仓库根 sql/ 的表一一对应，只映射用到的列。
//
// 约定与 system/model 相同：逻辑删除列 deleted 不映射，查询经 framework/db.NotDeleted，删除经 framework/db.MarkDeleted；
// 可空列与 Java 里可能为 null 的字段用指针，插入时 nil 不写，更新时只写调用方给出的列。
//
// 忽略租户的表（Java 标注 @TenantIgnore 的实体，查询不加租户条件）：
//   - infra_config：ConfigDO 标注 @TenantIgnore，表没有 tenant_id 列。
package model

import (
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// 表名。
const (
	TableConfig = "infra_config" // 无 tenant_id
)

// Audit 审计字段，对应 Java BaseDO（creator、create_time、updater、update_time）。
type Audit struct {
	Creator    *string   `gorm:"column:creator"`
	CreateTime time.Time `gorm:"column:create_time"`
	Updater    *string   `gorm:"column:updater"`
	UpdateTime time.Time `gorm:"column:update_time"`
}

// Config infra_config，对应 Java ConfigDO（@TenantIgnore）。
type Config struct {
	ID        int64   `gorm:"column:id;primaryKey"`
	Category  string  `gorm:"column:category"`
	Type      int     `gorm:"column:type"`
	Name      string  `gorm:"column:name"`
	ConfigKey string  `gorm:"column:config_key"`
	Value     string  `gorm:"column:value"`
	Visible   db.Bit  `gorm:"column:visible"`
	Remark    *string `gorm:"column:remark"`
	Audit
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	common := []string{"creator", "create_time", "updater", "update_time", "deleted"}
	with := func(columns ...string) []string { return append(columns, common...) }
	return map[string][]string{
		TableConfig: with("id", "category", "type", "name", "config_key", "value", "visible", "remark"),
	}
}
