package db

import (
	"sync"
	"testing"

	"gorm.io/gorm/schema"
)

// 文本列的切片类型应解析成普通字段：解析出错时 gorm 绕过配置的日志器直接输出，且不缓存 schema。
func TestTextSliceTypesParseAsColumns(t *testing.T) {
	type row struct {
		ID       int64            `gorm:"column:id"`
		Websites StringList       `gorm:"column:websites"`
		DeptIDs  LongSet          `gorm:"column:dept_ids"`
		Options  JSONList[string] `gorm:"column:options"`
	}
	parsed, err := schema.Parse(&row{}, &sync.Map{}, schema.NamingStrategy{})
	if err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"websites", "dept_ids", "options"} {
		field := parsed.LookUpField(name)
		if field == nil || field.DataType != schema.String || field.DBName != name {
			t.Fatalf("%s 应是文本列：%+v", name, field)
		}
	}
	if len(parsed.Relationships.Relations) != 0 {
		t.Fatalf("不应解析出关联：%v", parsed.Relationships.Relations)
	}
}
