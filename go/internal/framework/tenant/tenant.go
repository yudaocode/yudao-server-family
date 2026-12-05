// Package tenant 是访问带 tenant_id 的表时的租户作用域，对应 Java TenantContextHolder + TenantDatabaseInterceptor。
//
// repo 函数通过参数接收 Scope，用 Scope.Table 取已经加好租户条件的查询句柄，插入时用 Scope.InsertID 取租户编号。
// 租户不从 context 隐式读取；忽略租户只能显式写 Ignore(原因)。
package tenant

import (
	"fmt"

	"gorm.io/gorm"
)

// Scope 租户作用域：按某个租户过滤与写入，或显式忽略租户。
type Scope struct {
	id     int64
	ignore bool
	reason string
}

// Of 按租户过滤与写入。
func Of(id int64) Scope {
	return Scope{id: id}
}

// Ignore 忽略租户（Java @TenantIgnore / TenantUtils.executeIgnore），reason 写明依据。
func Ignore(reason string) Scope {
	return Scope{ignore: true, reason: reason}
}

// ID 返回租户编号；忽略租户时 ok 为 false。
func (s Scope) ID() (id int64, ok bool) {
	return s.id, !s.ignore
}

// IsIgnore 是否忽略租户。
func (s Scope) IsIgnore() bool {
	return s.ignore
}

// Table 返回指定表的查询句柄，按租户过滤时已加上 `表.tenant_id = ?`。
func (s Scope) Table(db *gorm.DB, table string) *gorm.DB {
	query := db.Table(table)
	if !s.ignore {
		query = query.Where(table+".tenant_id = ?", s.id)
	}
	return query
}

// Where 给已有查询追加某张表的租户条件（联表时每张带租户的表都要加）。
func (s Scope) Where(query *gorm.DB, table string) *gorm.DB {
	if s.ignore {
		return query
	}
	return query.Where(table+".tenant_id = ?", s.id)
}

// InsertID 插入带租户的表时写入的租户编号；忽略租户的作用域不能写带租户的表（Java 此时 NPE）。
func (s Scope) InsertID() (int64, error) {
	if s.ignore {
		return 0, fmt.Errorf("忽略租户（%s）时不能写入带租户的表", s.reason)
	}
	return s.id, nil
}

func (s Scope) String() string {
	if s.ignore {
		return "ignore(" + s.reason + ")"
	}
	return fmt.Sprintf("tenant(%d)", s.id)
}
