// Package datapermission 部门数据权限，对应 Java yudao-spring-boot-starter-biz-data-permission 的
// framework.datapermission（core/rule/dept 的 DeptDataPermissionRule、core/annotation 的 `@DataPermission(enable = false)`），
// 以及 yudao-common 里的 DeptDataPermissionRespDTO。
//
// 只作用于 system_users（dept_id、id）和 system_dept（id），由这两个 repo 显式拼条件，不做通用的 SQL 改写。
// 条件形态与 Java 一致：
//   - All 为真：不加条件；
//   - 部门条件 `dept_col IN (...)` 与本人条件 `user_col = 登录用户` 取并集；
//   - 两者都没有时恒为假（Java 生成 `null = null`）。
//
// Java 的规则对查询、更新、删除都生效，这里的 repo 同样在查询、计数、更新与删除上加条件。
package datapermission

import (
	"errors"
	"log/slog"
	"slices"

	"gorm.io/gorm"
)

// DeptDataPermission Java DeptDataPermissionRespDTO。
type DeptDataPermission struct {
	// All 可查看全部数据。
	All bool
	// Self 可查看自己的数据。
	Self bool
	// DeptIDs 可查看的部门编号。
	DeptIDs []int64
	// NullDept 部门编号集合里有 null（自定义数据范围的 data_scope_dept_ids 含 null 成员）。Java 的集合照样带着 null，
	// 规则拼 `IN` 时 LongValue::new 拆箱 NPE，所以只要不是全部数据权限，带部门条件的查询都按系统异常失败。
	NullDept bool
}

// errNullDept 部门条件里有 null 成员（Java DeptDataPermissionRule#buildDeptExpression 拆箱 NPE）。
var errNullDept = errors.New("数据权限的部门编号含 null（DeptDataPermissionRule 拆箱失败）")

// Scope repo 的数据范围参数。
type Scope struct {
	userID     int64
	permission DeptDataPermission
	ignore     bool
	reason     string
}

// Of 按登录管理员的部门数据权限过滤。
func Of(userID int64, permission DeptDataPermission) Scope {
	return Scope{userID: userID, permission: permission}
}

// Ignore 不过滤，reason 写明依据：Java `@DataPermission(enable = false)`、`DataPermissionUtils.executeIgnore`，
// 或 Java 规则本身不生效的情形（跨租户访问 skipPermissionCheck、非管理员）。
func Ignore(reason string) Scope {
	return Scope{ignore: true, reason: reason}
}

// IsIgnore 是否不过滤。
func (s Scope) IsIgnore() bool {
	return s.ignore
}

// Permission 数据权限（不过滤时为全部）。
func (s Scope) Permission() DeptDataPermission {
	if s.ignore {
		return DeptDataPermission{All: true}
	}
	return s.permission
}

// UserID 登录用户编号（不过滤时为 0）。
func (s Scope) UserID() int64 {
	return s.userID
}

// never 恒假条件，对应 Java 的 `null = null`。
const never = "1 = 0"

// Users system_users 的条件：`dept_id IN (...) OR id = 登录用户`。table 为表名或别名。
func (s Scope) Users(query *gorm.DB, table string) *gorm.DB {
	return s.apply(query, table+".dept_id", table+".id")
}

// Dept system_dept 的条件：`id IN (...)`；没有本人列，只有「仅本人」权限时看不到任何部门。
func (s Scope) Dept(query *gorm.DB, table string) *gorm.DB {
	return s.apply(query, table+".id", "")
}

func (s Scope) apply(query *gorm.DB, deptColumn, userColumn string) *gorm.DB {
	if s.ignore || s.permission.All {
		return query
	}
	permission := s.permission
	if permission.NullDept {
		// 先 Where 取得本次查询自己的实例，再挂错误，不污染传进来的根连接
		failed := query.Where(never)
		_ = failed.AddError(errNullDept)
		return failed
	}
	if len(permission.DeptIDs) == 0 && !permission.Self {
		return query.Where(never)
	}
	hasDept := len(permission.DeptIDs) > 0
	hasUser := permission.Self && userColumn != ""
	switch {
	case hasDept && hasUser:
		return query.Where("("+deptColumn+" IN ? OR "+userColumn+" = ?)", permission.DeptIDs, s.userID)
	case hasDept:
		return query.Where(deptColumn+" IN ?", permission.DeptIDs)
	case hasUser:
		return query.Where(userColumn+" = ?", s.userID)
	}
	slog.Warn("数据权限没有可用条件，按无权查看处理", "userId", s.userID)
	return query.Where(never)
}

// AllowsNullDept validateDeptListDataScope 对 null 部门编号的判定：跳过校验、全部数据权限，或部门集合本身含 null
// （CollUtil.contains(deptIds, null)）时通过。
func (s Scope) AllowsNullDept() bool {
	return s.ignore || s.permission.All || s.permission.NullDept
}

// AllowsDept Java DeptServiceImpl#validateDeptListDataScope 的判定：部门是否在可操作范围内。
func (s Scope) AllowsDept(deptID int64) bool {
	if s.ignore || s.permission.All {
		return true
	}
	return slices.Contains(s.permission.DeptIDs, deptID)
}
