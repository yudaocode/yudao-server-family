package db

import "fmt"

// AutoID 创建接口请求体里的 id 对应 MyBatis-Plus `IdType.AUTO`（yudao `id-type: NONE` 在 MySQL 上适配为 AUTO）的写法：
// 实体经 BeanUtils/MapStruct 同名映射带上 id，非 null 时 INSERT 写入该列，主键冲突按系统异常。返回值交给 InsertRow：
// 非 0 时照写，0 时不写、由数据库自增。
//
//   - 正数：照写（MySQL 8.4 实测，见 e2e/go/test_system_explicit_id.py）。
//   - null、0：自增。Java 写入 0 时 MySQL 默认 sql_mode 同样自增，结果一致。
//   - 负数：照写，写入后由 CheckGeneratedKey 按系统异常结束（见该函数）。
func AutoID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}

// CheckGeneratedKey 写入成功后对照 Java 回填自增主键的结果。负数编号写入后，Connector/J 9.7.0 把生成键按
// BIGINT UNSIGNED 返回（-5 为 18446744073709551611），MyBatis 3.5.19 以 Long 读取时越界，抛
// ExecutorException（根因 SQLDataException），请求按系统异常结束；没有事务（四个创建方法都没有 @Transactional），
// 行已提交、保留。MyBatis-Plus 3.5.18.1 + MySQL 8.4 实跑见 go/AGENTS.md 第 13 节。非负编号返回 nil。
func CheckGeneratedKey(id int64) error {
	if id >= 0 {
		return nil
	}
	return fmt.Errorf("Error getting generated key or setting result to parameter object. "+
		"Cause: java.sql.SQLDataException: Value '%d' is outside of valid range for type java.lang.Long", uint64(id))
}
