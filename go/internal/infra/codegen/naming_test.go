package codegen

import (
	"database/sql"
	"strconv"
	"testing"

	"yudao-server-family/go/internal/infra/enums"
)

// 期望值来自 hutool 5.8.48、MyBatis Plus 3.5.18.1 的实际结果（与 Rust 侧同一组用例）。
func TestHutoolNaming(t *testing.T) {
	cases := []struct{ got, want string }{
		{toUnderlineCase("DictType"), "dict_type"},
		{toUnderlineCase("Demo01Contact"), "demo01_contact"},
		{toUnderlineCase("ABCDef"), "ABC_def"},
		{toUnderlineCase("ABC"), "ABC"},
		{toSymbolCase("aBC", '-'), "a-BC"},
		{toSymbolCase("Demo03Student", '-'), "demo03-student"},
		{toSymbolCase("studentId", '-'), "student-id"},
		{toCamelCase("dict_type"), "dictType"},
		{toCamelCase("demo01_contact"), "demo01Contact"},
		{toCamelCase("Abc"), "Abc"},
		{toCamelCase("ab__CD_"), "abCd"},
		{subBefore("system_dict_type", "_"), "system"},
		{subBefore("dict", "_"), "dict"},
		{subBefore("_dict", "_"), ""},
		{subAfter("system_dict_type", "_"), "dict_type"},
		{subAfter("dict", "_"), ""},
		{removeSuffixIgnoreCase("示例联系人表", "表"), "示例联系人"},
		{removeSuffixIgnoreCase("Users TABLE", "table"), "Users "},
		{removePrefix("SystemDept", "System"), "Dept"},
		{removePrefix("Dept", "system"), "Dept"},
		{sanitizeComment(`a"b'c`), "a“b‘c"},
		{removeLineContains("a\nxb\nc\n\n", "x"), "a\nc"},
		{removeLineContains("\nx\nb", "x"), "\nb"},
		{underlineToCamel("create_time"), "createTime"},
		{underlineToCamel("USER_ID"), "userId"},
		{underlineToCamel("userName"), "userName"},
		{underlineToCamel("Id"), "id"},
		{underlineToCamel("_a__b_"), "aB"},
		{underlineToCamel("c_int_unsigned"), "cIntUnsigned"},
		{underlineToCamel("Mixed_Case"), "mixedCase"},
	}
	for i, c := range cases {
		if c.got != c.want {
			t.Errorf("case %d: got %q, want %q", i, c.got, c.want)
		}
	}
}

func TestTypes(t *testing.T) {
	for _, c := range []struct {
		jdbc          string
		length, scale int64
		want          string
	}{
		{"DECIMAL", 10, 2, "BigDecimal"}, {"DECIMAL", 10, 0, "Long"}, {"DECIMAL", 5, 0, "Integer"},
		{"DECIMAL", 4, 0, "Short"}, {"DECIMAL", 19, 0, "BigDecimal"}, {"BIT", 8, 0, "byte[]"}, {"BIT", 1, 0, "Boolean"},
		{"OTHER", 0, 0, "Object"}, {"TIMESTAMP", 0, 0, "LocalDateTime"}, {"LONGVARCHAR", 0, 0, "String"},
	} {
		if got := javaTypeOf(c.jdbc, c.length, c.scale); got != c.want {
			t.Errorf("javaTypeOf(%s,%d,%d) = %s, want %s", c.jdbc, c.length, c.scale, got, c.want)
		}
	}
	if got := mysqlJDBCType("tinyint", "tinyint(1)"); got != "BIT" {
		t.Errorf("tinyint(1) = %s", got)
	}
	if got := mysqlJDBCType("tinyint", "tinyint"); got != "TINYINT" {
		t.Errorf("tinyint = %s", got)
	}
	for raw, want := range map[string]string{"  ": "", "a\r\nb": "a\tb", "　": ""} {
		if got := formatComment(sql.NullString{String: raw, Valid: true}); got != want {
			t.Errorf("formatComment(%q) = %q", raw, got)
		}
	}
	if formatComment(sql.NullString{}) != "" {
		t.Error("formatComment(null)")
	}
}

// 期望值来自 MyBatis Plus 3.5.18.1 JdbcUtils#getDbType 的实际运行结果（加上 yudao 的归类）。
func TestDbTypeOfURL(t *testing.T) {
	for url, want := range map[string]string{
		"jdbc:mysql://h/db": "MYSQL", "JDBC:MYSQL://H/DB": "MYSQL", "jdbc:mariadb://h": "MARIADB",
		"jdbc:oracle:thin:@h": "ORACLE", "jdbc:sqlserver2012://h": "OTHER", "jdbc:sqlserver://h": "SQL_SERVER",
		"jdbc:jtds:sqlserver://h": "SQL_SERVER2005", "jdbc:postgresql://h/db": "POSTGRE_SQL", "jdbc:dm8://h": "DM",
		"jdbc:kingbase8://h": "KINGBASE_ES", "jdbc:oscar://h": "OSCAR", "jdbc:oceanbase://h": "OCEAN_BASE",
		"jdbc:h2:mem:x": "H2", "jdbc:highgo://h": "POSTGRE_SQL", "jdbc:opengauss://h": "POSTGRE_SQL",
		"jdbc:gaussdb://h": "POSTGRE_SQL", "jdbc:greenplum://h": "OTHER",
	} {
		if got := dbTypeOfURL(url); got != want {
			t.Errorf("dbTypeOfURL(%q) = %s, want %s", url, got, want)
		}
	}
}

func TestTableNameMatches(t *testing.T) {
	for _, c := range []struct {
		pattern, table string
		want           bool
	}{
		{excludeTables[0], "act_x", true}, {excludeTables[0], "QRTZ_X", true}, {excludeTables[0], "act_", false},
		{excludeTables[1], "hs_x", true}, {excludeTables[2], "a$b", true}, {excludeTables[2], "a$", true},
		{excludeTables[2], "$a", false}, {"probe_types", "PROBE_TYPES", true}, {"probe.types", "probe_types", true},
		{"probe", "probe_types", false},
	} {
		if got, err := tableNameMatches(c.pattern, c.table); got != c.want || err != nil {
			t.Errorf("tableNameMatches(%q, %q) = %v %v", c.pattern, c.table, got, err)
		}
	}
	tables := []dbTable{{Name: "b"}, {Name: "B"}, {Name: "a_b"}, {Name: "a"}}
	sortByName(tables)
	if got := tables[0].Name + tables[1].Name + tables[2].Name + tables[3].Name; got != "Baa_bb" {
		t.Errorf("sortByName = %s", got)
	}
}

// 期望值来自 Java 实跑：DatabaseTableServiceImpl#getTable 与 MyBatis-Plus Generator 3.5.18.1，库里是同样的五张表。
func TestFilterTablesMatchesJava(t *testing.T) {
	all := []dbTable{{Name: "z$x"}, {Name: "b_probe"}, {Name: "a_probe"}, {Name: "QRTZ_JOB"}, {Name: "ACT_RU"}}
	for name, want := range map[string]string{
		"": "a_probe", ",": "ACT_RU", ",,": "ACT_RU", " ": "", "b_probe,a_probe": "a_probe", "zzz,b_probe": "b_probe",
		",b_probe": "b_probe", "b_probe,": "b_probe", " b_probe": "", "zzz, b_probe": "", "B_PROBE": "b_probe", "b_.*": "b_probe",
		"ACT_RU": "ACT_RU", "^zzz_none.*$": "",
	} {
		got, err := filterTables(all, name)
		if err != nil || (want == "") != (len(got) == 0) || want != "" && got[0].Name != want {
			t.Errorf("%q：%v %v，Java 取 %q", name, got, err, want)
		}
	}
	// 正则不合法：Java 抛 PatternSyntaxException
	for _, name := range []string{"[", "zzz,[", "[,b_probe"} {
		if got, err := filterTables(all, name); err == nil {
			t.Errorf("%q 应报错：%v", name, got)
		}
	}
}

func TestBuilder(t *testing.T) {
	table := buildTable(&dbTableInfo{Name: "yudao_demo01_contact", Comment: `示例"联系人"表`})
	if table.ModuleName != "yudao" || table.BusinessName != "demo01contact" || table.ClassName != "Demo01Contact" ||
		table.ClassComment != "示例“联系人“" || table.TableComment != `示例"联系人"表` || table.TemplateType != enums.CodegenTemplateTypeOne {
		t.Errorf("buildTable = %+v", table)
	}
	table = buildTable(&dbTableInfo{Name: "single"})
	if table.ModuleName != "single" || table.BusinessName != "" || table.ClassName != "" {
		t.Errorf("buildTable(single) = %+v", table)
	}
	field := func(name, property, javaType string, key bool) dbField {
		return dbField{Name: name, JDBCType: "VARCHAR", JavaType: javaType, PropertyName: property, Nullable: true,
			KeyFlag: key, Comment: `说明"引号'`}
	}
	columns := buildColumns(7, []dbField{
		field("id", "id", "Long", true), field("user_name", "userName", "String", false),
		field("status", "status", "Byte", false), field("create_time", "createTime", "LocalDateTime", false),
		field("updater", "updater", "String", false), field("is_ok", "isOk", "Boolean", false),
		field("avatar_url", "avatarUrl", "String", false), field("birth_date", "birthDate", "LocalDate", false),
	})
	ops := func(i int) [4]bool {
		c := columns[i]
		return [4]bool{bool(c.CreateOperation), bool(c.UpdateOperation), bool(c.ListOperation), bool(c.ListOperationResult)}
	}
	if columns[0].OrdinalPosition != 1 || ops(0) != [4]bool{false, true, false, true} || columns[0].HTMLType != "input" {
		t.Errorf("id = %+v", columns[0])
	}
	if id, err := strconv.Atoi(*columns[0].Example); err != nil || id < 1 || id >= 32767 {
		t.Errorf("id example = %s", *columns[0].Example)
	}
	if ops(1) != [4]bool{true, true, true, true} || columns[1].ListOperationCondition != "LIKE" {
		t.Errorf("userName = %+v", columns[1])
	}
	if columns[2].JavaType != "Integer" || columns[2].HTMLType != "radio" {
		t.Errorf("status = %+v", columns[2])
	}
	if ops(3) != [4]bool{false, false, true, true} || columns[3].ListOperationCondition != "BETWEEN" || columns[3].HTMLType != "datetime" {
		t.Errorf("createTime = %+v", columns[3])
	}
	if ops(4) != [4]bool{false, false, false, false} || columns[5].HTMLType != "radio" {
		t.Errorf("updater/isOk = %+v %+v", columns[4], columns[5])
	}
	if columns[6].Example == nil || *columns[6].Example != "https://www.iocoder.cn" {
		t.Errorf("avatarUrl example = %v", columns[6].Example)
	}
	if columns[7].HTMLType != "datetime" || columns[7].ListOperationCondition != "BETWEEN" || columns[7].OrdinalPosition != 8 ||
		columns[7].ColumnComment != "说明“引号‘" || columns[7].TableID != 7 {
		t.Errorf("birthDate = %+v", columns[7])
	}
}
