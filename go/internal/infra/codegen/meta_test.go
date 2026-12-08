package codegen

import "testing"

// 期望值来自 pgjdbc 42.7.14 getColumns 的实际结果（与 Rust infra::codegen::meta 的同名用例一致）。
func TestPostgresJDBCType(t *testing.T) {
	for _, c := range []struct{ typeName, typtype, category, want string }{
		{"int8", "b", "N", "BIGINT"},
		{"oid", "b", "N", "BIGINT"},
		{"bool", "b", "B", "BIT"},
		{"text", "b", "S", "VARCHAR"},
		{"timestamptz", "b", "D", "TIMESTAMP"},
		{"timetz", "b", "D", "TIME"},
		{"bytea", "b", "U", "BINARY"},
		{"money", "b", "N", "DOUBLE"},
		{"xml", "b", "U", "SQLXML"},
		{"jsonb", "b", "U", "OTHER"},
		{"varbit", "b", "V", "OTHER"},
		{"_int4", "b", "A", "ARRAY"},
		{"mood", "e", "E", "VARCHAR"},
		{"my_domain", "d", "S", "DISTINCT"},
		{"my_row", "c", "C", "STRUCT"},
		{"char", "b", "Z", "CHAR"},
		{"refcursor", "b", "U", "OTHER"},
		{"point", "b", "G", "OTHER"},
	} {
		if got := postgresJDBCType(c.typeName, c.typtype, c.category); got != c.want {
			t.Errorf("%s：%s，期望 %s", c.typeName, got, c.want)
		}
	}
}

func TestPostgresLength(t *testing.T) {
	for _, c := range []struct {
		typeName      string
		typmod        int64
		length, scale int64
	}{
		{"bool", -1, 1, 0},
		{"bit", 8, 8, 0},
		{"numeric", (10<<16 | 2) + 4, 10, 2}, // numeric(10,2)
		{"numeric", -1, 0, 0},
		{"int4", -1, 0, 0},
	} {
		if length, scale := postgresLength(c.typeName, c.typmod); length != c.length || scale != c.scale {
			t.Errorf("%s(%d)：(%d, %d)，期望 (%d, %d)", c.typeName, c.typmod, length, scale, c.length, c.scale)
		}
	}
	if got := javaTypeOf("NUMERIC", 0, 0); got != "Short" {
		t.Errorf("不带精度的 numeric：%s", got)
	}
	if got := javaTypeOf("DISTINCT", 20, 0); got != "Object" {
		t.Errorf("域：%s", got)
	}
}
