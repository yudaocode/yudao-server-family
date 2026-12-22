package codegen

import (
	"os"
	"testing"
	"time"

	fwdb "yudao-server-family/go/internal/framework/db"
)

// Java 类型按类型名包含的文字依次匹配，顺序决定结果。
func TestSQLServerJavaType(t *testing.T) {
	for typeName, want := range map[string]string{
		"bigint": "Long", "tinyint": "Integer", "bit": "Boolean", "nvarchar": "String", "ntext": "String", "xml": "String",
		"date": "LocalDate", "time": "LocalTime", "datetime2": "LocalDateTime", "datetimeoffset": "LocalDateTime",
		"decimal": "Double", "money": "BigDecimal", "float": "Float", "varbinary": "byte[]", "uniqueidentifier": "String",
	} {
		if got := sqlServerJavaType(typeName); got != want {
			t.Errorf("%s：%s，期望 %s", typeName, got, want)
		}
	}
}

// 真库读表：主键、可空、注释、列顺序与系统表排除。只在设置 YUDAO_TEST_SQLSERVER_URL 时运行，表用完即删。
func TestSQLServerMetaLive(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_SQLSERVER_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_SQLSERVER_URL")
	}
	gdb, err := fwdb.Open(rawURL, time.UTC, 2)
	if err != nil {
		t.Fatal(err)
	}
	conn, err := gdb.DB()
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	exec := func(query string) {
		t.Helper()
		if _, err := conn.ExecContext(t.Context(), query); err != nil {
			t.Fatal(err)
		}
	}
	for _, table := range []string{"go_meta_probe", "qrtz_go_meta_probe"} {
		exec("CREATE TABLE " + table + " (id bigint IDENTITY PRIMARY KEY, user_name nvarchar(50) NOT NULL, birthday date NULL, create_time datetime2 NOT NULL)")
		defer conn.Exec("DROP TABLE " + table)
	}
	exec("EXEC sp_addextendedproperty 'MS_Description', N'探针表', 'SCHEMA', 'dbo', 'TABLE', 'go_meta_probe'")
	exec("EXEC sp_addextendedproperty 'MS_Description', N'用户名', 'SCHEMA', 'dbo', 'TABLE', 'go_meta_probe', 'COLUMN', 'user_name'")

	reader := metaReader{conn: conn, dialect: fwdb.DbTypeSQLServer}
	tables, err := reader.listTables(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	found := false
	for _, table := range tables {
		found = found || table == dbTable{Name: "go_meta_probe", Comment: "探针表"}
		if table.Name == "qrtz_go_meta_probe" {
			t.Error("定时任务的表没有排除")
		}
	}
	if !found {
		t.Errorf("列表缺少探针表：%v", tables)
	}
	info, err := reader.getTable(t.Context(), "GO_META_PROBE")
	if err != nil || info == nil {
		t.Fatalf("%v %v", info, err)
	}
	want := []dbField{
		{Name: "id", JDBCType: "BIGINT", JavaType: "Long", PropertyName: "id", KeyFlag: true},
		{Name: "user_name", JDBCType: "NVARCHAR", JavaType: "String", PropertyName: "userName", Comment: "用户名"},
		{Name: "birthday", JDBCType: "DATE", JavaType: "LocalDate", PropertyName: "birthday", Nullable: true},
		{Name: "create_time", JDBCType: "TIMESTAMP", JavaType: "LocalDateTime", PropertyName: "createTime"},
	}
	if !info.HavePrimaryKey || len(info.Fields) != len(want) {
		t.Fatalf("%+v", info)
	}
	for i := range want {
		if info.Fields[i] != want[i] {
			t.Errorf("得到 %+v\n应为 %+v", info.Fields[i], want[i])
		}
	}
}
