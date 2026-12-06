package db

// AutoID 创建接口请求体里的 id 对应 MyBatis-Plus `IdType.AUTO`（yudao `id-type: NONE` 在 MySQL 上适配为 AUTO）的写法：
// 实体经 BeanUtils/MapStruct 同名映射带上 id，非 null 时 INSERT 写入该列，主键冲突按系统异常。返回值交给 InsertRow：
// 非 0 时照写，0 时不写、由数据库自增。
//
//   - 正数：照写（MySQL 8.4 实测，见 e2e/go/test_system_explicit_id.py）。
//   - null、0：自增。Java 写入 0 时 MySQL 默认 sql_mode 同样自增，结果一致。
//   - 负数：Java 会把负数写进 bigint 主键，但 Connector/J 回填自增键时按无符号处理，返回值未实证；这里保守地按自增处理，
//     差异登记在 go/AGENTS.md 第 13 节。
func AutoID(id *int64) int64 {
	if id == nil || *id <= 0 {
		return 0
	}
	return *id
}
