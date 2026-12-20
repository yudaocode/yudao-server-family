package db

import (
	"database/sql/driver"
	"encoding/json"
	"fmt"
	"reflect"
	"slices"
	"strconv"
	"strings"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/schema"
)

// InsertRow 按 MyBatis-Plus insert 写入一行并回填主键（PostgreSQL 先取序列值，见 assignSequenceID）：值为 nil 的
// 指针字段不写（取列默认值，对应默认的 NOT_NULL 字段策略）；审计字段按 yudao DefaultDBFieldHandler#insertFill 填充：CreateTime、UpdateTime 为零值时
// 取当前时间，Creator、Updater 为 nil 时取 operator（当前请求的登录用户，匿名为 nil 则不写）。
func InsertRow(tx *gorm.DB, table string, row any, operator *int64) error {
	value := reflect.ValueOf(row)
	if value.Kind() != reflect.Pointer || value.Elem().Kind() != reflect.Struct {
		return fmt.Errorf("InsertRow 的 row 必须是结构体指针，实际是 %T", row)
	}
	fillInsert(value.Elem(), operator, time.Now())
	if IsPostgres(tx) {
		if err := assignSequenceID(tx, table, value.Elem()); err != nil {
			return err
		}
	}
	omit := nilColumns(value.Elem())
	if len(omit) > 0 {
		tx = tx.Omit(omit...)
	}
	return tx.Table(table).Create(row).Error
}

// InsertRowFilled 同 InsertRow，但 creator、updater 无条件写入：MyBatis-Plus 对带 fill 的字段不加非空判断，
// 匿名请求（operator 为 nil）写 SQL NULL，不取列默认值（Java 9be291b8 双库实跑：匿名登录签发的访问令牌、刷新令牌）。
func InsertRowFilled(tx *gorm.DB, table string, row any, operator *int64) error {
	value := reflect.ValueOf(row)
	if value.Kind() != reflect.Pointer || value.Elem().Kind() != reflect.Struct {
		return fmt.Errorf("InsertRowFilled 的 row 必须是结构体指针，实际是 %T", row)
	}
	fillInsert(value.Elem(), operator, time.Now())
	if IsPostgres(tx) {
		if err := assignSequenceID(tx, table, value.Elem()); err != nil {
			return err
		}
	}
	var omit []string
	for _, column := range nilColumns(value.Elem()) {
		if column != "creator" && column != "updater" {
			omit = append(omit, column)
		}
	}
	if len(omit) > 0 {
		tx = tx.Omit(omit...)
	}
	return tx.Table(table).Create(row).Error
}

func fillInsert(row reflect.Value, operator *int64, now time.Time) {
	for _, name := range []string{"CreateTime", "UpdateTime"} {
		if field := row.FieldByName(name); field.IsValid() && field.Type() == reflect.TypeOf(time.Time{}) && field.Interface().(time.Time).IsZero() {
			field.Set(reflect.ValueOf(now))
		}
	}
	if operator == nil {
		return
	}
	text := strconv.FormatInt(*operator, 10)
	for _, name := range []string{"Creator", "Updater"} {
		if field := row.FieldByName(name); field.IsValid() && field.Type() == reflect.TypeOf((*string)(nil)) && field.IsNil() {
			field.Set(reflect.ValueOf(&text))
		}
	}
}

// nilColumns 结构体里值为 nil 的指针字段（含实现了 driver.Valuer 的 nil 切片类型）对应的列名。
func nilColumns(row reflect.Value) []string {
	var columns []string
	for i := 0; i < row.NumField(); i++ {
		field := row.Type().Field(i)
		if !field.IsExported() {
			continue
		}
		value := row.Field(i)
		if field.Anonymous && value.Kind() == reflect.Struct {
			columns = append(columns, nilColumns(value)...)
			continue
		}
		isNil := (value.Kind() == reflect.Pointer || value.Kind() == reflect.Slice) && value.IsNil()
		if !isNil {
			continue
		}
		if column := columnOf(field); column != "" {
			columns = append(columns, column)
		}
	}
	return columns
}

func columnOf(field reflect.StructField) string {
	settings := schema.ParseTagSetting(field.Tag.Get("gorm"), ";")
	return settings["COLUMN"]
}

// Updates 按 MyBatis-Plus updateById 更新：只写 values 给出的列（调用方只放非 null 的字段，或 Java 用
// FieldStrategy.ALWAYS 的列），并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater。
// query 是已经加好主键、租户与逻辑删除条件的查询，返回受影响的行数。
func Updates(query *gorm.DB, values map[string]any, operator *int64) (int64, error) {
	values["update_time"] = time.Now()
	if operator != nil {
		values["updater"] = strconv.FormatInt(*operator, 10)
	}
	result := query.Updates(values)
	return result.RowsAffected, result.Error
}

// SetIfNotNil 值非 nil 时放进待更新的列。
func SetIfNotNil[T any](values map[string]any, column string, value *T) {
	if value != nil {
		values[column] = *value
	}
}

// LongSet 对应 Java `Set<Long>` + MyBatis-Plus JacksonTypeHandler：库里存 JSON 数组文本（如 `[1,2]`）。NULL 与空白文本
// 读成 nil（AbstractJsonTypeHandler 对 StringUtils.isBlank 的文本返回 null），`[]` 读成空集合；
// 读取与写入都按 Java HashSet 的遍历顺序去重排列（HashSetOrder）。
type LongSet []int64

// Scan 读取 JSON 数组文本。
func (s *LongSet) Scan(value any) error {
	var text string
	switch v := value.(type) {
	case nil:
		*s = nil
		return nil
	case []byte:
		text = string(v)
	case string:
		text = v
	default:
		return fmt.Errorf("无法把 %T 读成 Set<Long>", value)
	}
	if !hasText(text) {
		*s = nil
		return nil
	}
	var ids []int64
	if err := json.Unmarshal([]byte(text), &ids); err != nil {
		return fmt.Errorf("Set<Long> 列不是 JSON 数组: %w", err)
	}
	*s = Normalize(ids)
	return nil
}

// Value 写成 JSON 数组文本。
func (s LongSet) Value() (driver.Value, error) {
	if s == nil {
		return nil, nil
	}
	data, err := json.Marshal([]int64(Normalize(s)))
	return string(data), err
}

// GormDataType 声明列是文本：否则 nil 的 Value 推断不出类型，gorm 把切片字段当关联解析，每次查询都报错且不缓存 schema。
func (LongSet) GormDataType() string { return "string" }

// Normalize 去重并按 Java HashSet 的遍历顺序排列，nil 保持 nil。
func Normalize(ids []int64) LongSet {
	if ids == nil {
		return nil
	}
	return LongSet(HashSetOrder(ids))
}

// NullableLongSet 对应成员可能为 null 的 Java `Set<Long>` + JacksonTypeHandler（套餐 menu_ids、角色 data_scope_dept_ids）：
// Jackson 把 JSON 数组里的 null 原样放进 HashSet，写回时序列化成 null。NULL 与空白文本读成 nil；
// 成员去重并按 HashSetOrderNullable 排列。只用有效编号的地方用 IDs，遇到 null 要失败的地方先看 HasNull。
type NullableLongSet []*int64

// Scan 读取 JSON 数组文本。
func (s *NullableLongSet) Scan(value any) error {
	var text string
	switch v := value.(type) {
	case nil:
		*s = nil
		return nil
	case []byte:
		text = string(v)
	case string:
		text = v
	default:
		return fmt.Errorf("无法把 %T 读成 Set<Long>", value)
	}
	if !hasText(text) {
		*s = nil
		return nil
	}
	var ids []*int64
	if err := json.Unmarshal([]byte(text), &ids); err != nil {
		return fmt.Errorf("Set<Long> 列不是 JSON 数组: %w", err)
	}
	*s = NormalizeNullable(ids)
	return nil
}

// Value 写成 JSON 数组文本，null 成员写成 null。
func (s NullableLongSet) Value() (driver.Value, error) {
	if s == nil {
		return nil, nil
	}
	data, err := json.Marshal([]*int64(NormalizeNullable(s)))
	return string(data), err
}

// GormDataType 声明列是文本（见 LongSet.GormDataType）。
func (NullableLongSet) GormDataType() string { return "string" }

// IDs 非 null 的成员，保持集合顺序；nil 保持 nil。
func (s NullableLongSet) IDs() []int64 {
	if s == nil {
		return nil
	}
	ids := make([]int64, 0, len(s))
	for _, id := range s {
		if id != nil {
			ids = append(ids, *id)
		}
	}
	return ids
}

// HasNull 是否含 null 成员。
func (s NullableLongSet) HasNull() bool {
	return slices.Contains(s, nil)
}

// Equal CollUtil.isEqualList：按遍历顺序逐个比较（null 只等于 null），nil 只等于 nil。
func (s NullableLongSet) Equal(other NullableLongSet) bool {
	if (s == nil) != (other == nil) || len(s) != len(other) {
		return false
	}
	for i := range s {
		if (s[i] == nil) != (other[i] == nil) || (s[i] != nil && *s[i] != *other[i]) {
			return false
		}
	}
	return true
}

// NormalizeNullable 去重并按 Java HashSet 的遍历顺序排列（null 在 0 号桶），nil 保持 nil。
func NormalizeNullable(ids []*int64) NullableLongSet {
	if ids == nil {
		return nil
	}
	return NullableLongSet(HashSetOrderNullable(ids))
}

// StringList 对应 Java `List<String>` + yudao StringListTypeHandler：库里用 `,` 连接；读取时按 `,` 拆分并去掉
// 各段首尾空白、丢弃空段（Hutool StrUtil.splitTrim）。NULL 读成 nil。
type StringList []string

// Scan 读取逗号分隔文本。
func (l *StringList) Scan(value any) error {
	var text string
	switch v := value.(type) {
	case nil:
		*l = nil
		return nil
	case []byte:
		text = string(v)
	case string:
		text = v
	default:
		return fmt.Errorf("无法把 %T 读成 List<String>", value)
	}
	result := StringList{}
	for _, part := range strings.Split(text, ",") {
		if part = strings.TrimSpace(part); part != "" {
			result = append(result, part)
		}
	}
	*l = result
	return nil
}

// Value 用 `,` 连接。
func (l StringList) Value() (driver.Value, error) {
	if l == nil {
		return nil, nil
	}
	return strings.Join(l, ","), nil
}

// GormDataType 声明列是文本（见 LongSet.GormDataType）。
func (StringList) GormDataType() string { return "string" }

// JSONList 对应 Java `List<T>` + MyBatis-Plus JacksonTypeHandler（代码生成的多选字段）：库里存 JSON 数组文本，
// NULL 与空白文本读成 nil，写入保持原顺序。
type JSONList[T any] []T

// Scan 读取 JSON 数组文本。
func (l *JSONList[T]) Scan(value any) error {
	var text string
	switch v := value.(type) {
	case nil:
		*l = nil
		return nil
	case []byte:
		text = string(v)
	case string:
		text = v
	default:
		return fmt.Errorf("无法把 %T 读成 JSON 数组", value)
	}
	if !hasText(text) {
		*l = nil
		return nil
	}
	var values []T
	if err := json.Unmarshal([]byte(text), &values); err != nil {
		return fmt.Errorf("列不是 JSON 数组: %w", err)
	}
	*l = values
	return nil
}

// Value 写成 JSON 数组文本（不转义 HTML 字符，与 Jackson 一致）。
func (l JSONList[T]) Value() (driver.Value, error) {
	if l == nil {
		return nil, nil
	}
	var buf strings.Builder
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode([]T(l)); err != nil {
		return nil, err
	}
	return strings.TrimSuffix(buf.String(), "\n"), nil
}

// GormDataType 声明列是文本（见 LongSet.GormDataType）。
func (JSONList[T]) GormDataType() string { return "string" }
