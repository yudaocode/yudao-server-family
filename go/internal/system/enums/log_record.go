package enums

// LogRecordConstants：操作日志的模块类型与操作名。
const (
	LogUserType               = "SYSTEM 用户"
	LogUserCreateSubType      = "创建用户"
	LogUserUpdateSubType      = "更新用户"
	LogUserDeleteSubType      = "删除用户"
	LogUserUpdatePasswordType = "重置用户密码"
	LogRoleType               = "SYSTEM 角色"
	LogRoleCreateSubType      = "创建角色"
	LogRoleUpdateSubType      = "更新角色"
	LogRoleDeleteSubType      = "删除角色"
)
