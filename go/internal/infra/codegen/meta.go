package codegen

import (
	"context"
	"database/sql"
	"fmt"
	"regexp"
	"sort"
	"strings"
	"unicode"

	"yudao-server-family/go/internal/infra/db"
)

// 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData）。
//
// MySQL 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
// tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）换算；
// 对照结果是 Java 读取同一批 MySQL 8.4 表的实测（e2e/go/fixtures/codegen_mysql_meta.json）。PostgreSQL 数据源的读取
// 在双库阶段实跑验收后接入，在此之前按系统异常处理。

// excludeTables 列表时排除的表名（Java StrategyConfig.addExclude）：工作流、定时任务、Oracle 系统表与带 `$` 的表。
var excludeTables = []string{
	`ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+`,
	`IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+`,
	`[\S\s]+\$[\S\s]+|[\S\s]+\$`,
}

// dbTable 表（名称与注释）。
type dbTable struct {
	Name    string
	Comment string
}

// dbField 字段，对应 Generator TableField 里代码生成用到的部分。
type dbField struct {
	Name         string
	JDBCType     string // JdbcType#name()，如 BIGINT、VARCHAR
	JavaType     string // DbColumnType#getType()，如 Long、String
	PropertyName string
	Nullable     bool
	KeyFlag      bool
	Comment      string
}

// dbTableInfo 表结构，对应 Generator TableInfo。
type dbTableInfo struct {
	Name           string
	Comment        string
	HavePrimaryKey bool
	Fields         []dbField
}

// formatComment DatabaseMetaDataWrapper#formatComment：空白注释为空串，`\r\n` 换成制表符。
func formatComment(comment sql.NullString) string {
	if !comment.Valid || strings.TrimFunc(comment.String, unicode.IsSpace) == "" {
		return ""
	}
	return strings.ReplaceAll(comment.String, "\r\n", "\t")
}

// tableNameMatches StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当 Java 正则全匹配。
// Go 的 RE2 不支持的写法（如回溯引用）按不匹配处理。
func tableNameMatches(pattern, table string) bool {
	if strings.EqualFold(pattern, table) {
		return true
	}
	re, err := regexp.Compile(`^(?:` + pattern + `)$`)
	return err == nil && re.MatchString(table)
}

// mysqlJDBCType MySQL 列的 JDBC 类型名（Connector/J MysqlType 对应的 java.sql.Types）。
func mysqlJDBCType(dataType, columnType string) string {
	switch dataType {
	case "bit":
		return "BIT"
	case "tinyint":
		if strings.HasPrefix(columnType, "tinyint(1)") {
			return "BIT"
		}
		return "TINYINT"
	case "smallint":
		return "SMALLINT"
	case "mediumint", "int", "integer":
		return "INTEGER"
	case "bigint":
		return "BIGINT"
	case "float":
		return "REAL"
	case "double", "real":
		return "DOUBLE"
	case "decimal", "numeric":
		return "DECIMAL"
	case "date", "year":
		return "DATE"
	case "datetime", "timestamp":
		return "TIMESTAMP"
	case "time":
		return "TIME"
	case "char", "enum", "set":
		return "CHAR"
	case "varchar", "tinytext":
		return "VARCHAR"
	case "text", "mediumtext", "longtext", "json":
		return "LONGVARCHAR"
	case "binary":
		return "BINARY"
	case "varbinary", "tinyblob":
		return "VARBINARY"
	case "blob", "mediumblob", "longblob":
		return "LONGVARBINARY"
	case "geometry", "point", "linestring", "polygon", "multipoint", "multilinestring", "multipolygon",
		"geometrycollection", "geomcollection":
		return "BINARY"
	default:
		return "OTHER"
	}
}

// javaTypeOf Generator TypeRegistry#getColumnType（DateType.TIME_PACK）。
func javaTypeOf(jdbcType string, length, scale int64) string {
	switch jdbcType {
	case "BIT":
		if length > 1 {
			return "byte[]"
		}
		return "Boolean"
	case "BOOLEAN":
		return "Boolean"
	case "TINYINT":
		return "Byte"
	case "SMALLINT":
		return "Short"
	case "INTEGER":
		return "Integer"
	case "BIGINT":
		return "Long"
	case "FLOAT", "REAL", "DOUBLE":
		return "Double"
	case "DECIMAL", "NUMERIC":
		switch {
		case scale > 0 || length > 18:
			return "BigDecimal"
		case length > 9:
			return "Long"
		case length > 4:
			return "Integer"
		default:
			return "Short"
		}
	case "DATE":
		return "LocalDate"
	case "TIME":
		return "LocalTime"
	case "TIMESTAMP":
		return "LocalDateTime"
	case "CHAR", "VARCHAR", "LONGVARCHAR", "NCHAR", "NVARCHAR", "LONGNVARCHAR", "CLOB", "NCLOB":
		return "String"
	case "BINARY", "VARBINARY", "LONGVARBINARY", "BLOB":
		return "byte[]"
	default:
		return "Object"
	}
}

// metaReader 一个数据源连接上的表结构读取。
type metaReader struct {
	conn    *sql.DB
	dialect db.Dialect
}

func (r metaReader) checkDialect() error {
	if r.dialect != db.DialectMySQL {
		return fmt.Errorf("代码生成暂只支持读取 MySQL 数据源的表结构（当前为 %s）", r.dialect)
	}
	return nil
}

// allTables 当前库的全部普通表，不排除任何表。
func (r metaReader) allTables(ctx context.Context) ([]dbTable, error) {
	if err := r.checkDialect(); err != nil {
		return nil, err
	}
	rows, err := r.conn.QueryContext(ctx, "SELECT CAST(TABLE_NAME AS CHAR), CAST(TABLE_COMMENT AS CHAR) "+
		"FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var tables []dbTable
	for rows.Next() {
		var name string
		var comment sql.NullString
		if err := rows.Scan(&name, &comment); err != nil {
			return nil, err
		}
		tables = append(tables, dbTable{Name: name, Comment: formatComment(comment)})
	}
	return tables, rows.Err()
}

// sortByName Java Comparator.comparing(TableInfo::getName)：按 String#compareTo（UTF-16 码元）排序。
func sortByName(tables []dbTable) {
	sort.SliceStable(tables, func(i, j int) bool { return javaLess(tables[i].Name, tables[j].Name) })
}

// javaLess Java String#compareTo：按 UTF-16 码元比较。
func javaLess(a, b string) bool {
	ua, ub := utf16Units(a), utf16Units(b)
	for i := 0; i < len(ua) && i < len(ub); i++ {
		if ua[i] != ub[i] {
			return ua[i] < ub[i]
		}
	}
	return len(ua) < len(ub)
}

func utf16Units(text string) []uint16 {
	units := make([]uint16, 0, len(text))
	for _, r := range text {
		if r >= 0x10000 {
			r -= 0x10000
			units = append(units, uint16(0xD800+(r>>10)), uint16(0xDC00+(r&0x3FF)))
			continue
		}
		units = append(units, uint16(r))
	}
	return units
}

// listTables DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读取字段）。
func (r metaReader) listTables(ctx context.Context) ([]dbTable, error) {
	all, err := r.allTables(ctx)
	if err != nil {
		return nil, err
	}
	var tables []dbTable
	for _, table := range all {
		excluded := false
		for _, pattern := range excludeTables {
			if tableNameMatches(pattern, table.Name) {
				excluded = true
				break
			}
		}
		if !excluded {
			tables = append(tables, table)
		}
	}
	sortByName(tables)
	return tables, nil
}

// getTable DatabaseTableServiceImpl#getTable：按名匹配（忽略大小写相等或正则全匹配）后排序取第一张，没有时为 nil。
func (r metaReader) getTable(ctx context.Context, name string) (*dbTableInfo, error) {
	all, err := r.allTables(ctx)
	if err != nil {
		return nil, err
	}
	var matched []dbTable
	for _, table := range all {
		if tableNameMatches(name, table.Name) {
			matched = append(matched, table)
		}
	}
	if len(matched) == 0 {
		return nil, nil
	}
	sortByName(matched)
	table := matched[0]
	columns, err := r.mysqlFields(ctx, table.Name)
	if err != nil {
		return nil, err
	}
	// Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）
	var fields []dbField
	for _, field := range columns {
		replaced := false
		for i := range fields {
			if strings.ToLower(fields[i].Name) == strings.ToLower(field.Name) {
				fields[i], replaced = field, true
				break
			}
		}
		if !replaced {
			fields = append(fields, field)
		}
	}
	info := &dbTableInfo{Name: table.Name, Comment: table.Comment, Fields: fields}
	for _, field := range fields {
		info.HavePrimaryKey = info.HavePrimaryKey || field.KeyFlag
	}
	return info, nil
}

// mysqlFields MySQL 表的字段，按列顺序。
func (r metaReader) mysqlFields(ctx context.Context, table string) ([]dbField, error) {
	keys := map[string]bool{}
	keyRows, err := r.conn.QueryContext(ctx, "SELECT CAST(COLUMN_NAME AS CHAR) FROM information_schema.KEY_COLUMN_USAGE "+
		"WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND CONSTRAINT_NAME = 'PRIMARY'", table)
	if err != nil {
		return nil, err
	}
	for keyRows.Next() {
		var name string
		if err := keyRows.Scan(&name); err != nil {
			keyRows.Close()
			return nil, err
		}
		keys[name] = true
	}
	if err := keyRows.Close(); err != nil {
		return nil, err
	}
	rows, err := r.conn.QueryContext(ctx, "SELECT CAST(COLUMN_NAME AS CHAR), CAST(DATA_TYPE AS CHAR), CAST(COLUMN_TYPE AS CHAR), "+
		"CAST(IS_NULLABLE AS CHAR), CAST(COLUMN_COMMENT AS CHAR), CAST(NUMERIC_PRECISION AS SIGNED), CAST(NUMERIC_SCALE AS SIGNED) "+
		"FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION", table)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var fields []dbField
	for rows.Next() {
		var name, dataType, columnType, nullable string
		var comment sql.NullString
		var precision, scale sql.NullInt64
		if err := rows.Scan(&name, &dataType, &columnType, &nullable, &comment, &precision, &scale); err != nil {
			return nil, err
		}
		dataType, columnType = strings.ToLower(dataType), strings.ToLower(columnType)
		jdbcType := mysqlJDBCType(dataType, columnType)
		length := precision.Int64
		if jdbcType == "BIT" && dataType == "tinyint" {
			length = 1
		}
		fields = append(fields, dbField{
			Name: name, JDBCType: jdbcType, JavaType: javaTypeOf(jdbcType, length, scale.Int64),
			PropertyName: underlineToCamel(name), Nullable: nullable == "YES", KeyFlag: keys[name],
			Comment: formatComment(comment),
		})
	}
	return fields, rows.Err()
}

// dbTypeOfURL yudao JdbcUtils#getDbType（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL），
// 结果是 DbType 枚举名。
func dbTypeOfURL(url string) string {
	url = strings.ToLower(strings.TrimSpace(url))
	has := func(needle string) bool { return strings.Contains(url, needle) }
	matches := func(pattern string) bool { return regexp.MustCompile(pattern).MatchString(url) }
	var dbType string
	switch {
	case has(":mysql:") || has(":cobar:"):
		dbType = "MYSQL"
	case has(":mariadb:"):
		dbType = "MARIADB"
	case has(":oracle:"):
		dbType = "ORACLE"
	case has(":polardb:") || has(":polardb2:"):
		dbType = "POLARDB"
	case has(":sqlserver:") || has(":microsoft:"):
		dbType = "SQL_SERVER"
		if has(":jtds") {
			dbType = "SQL_SERVER2005"
		}
	case has(":postgresql:"):
		dbType = "POSTGRE_SQL"
	case has(":hsqldb:"):
		dbType = "HSQL"
	case has(":db2:"):
		dbType = "DB2"
	case has(":sqlite:"):
		dbType = "SQLITE"
	case has(":h2:"):
		dbType = "H2"
	case has(":lealone:"):
		dbType = "LEALONE"
	case matches(`:dm\d*:`):
		dbType = "DM"
	case has(":xugu:"):
		dbType = "XU_GU"
	case matches(`:kingbase\d*:`):
		dbType = "KINGBASE_ES"
	case has(":phoenix:"):
		dbType = "PHOENIX"
	case has(":zenith:"):
		dbType = "GAUSS"
	case has(":gaussdb:"):
		dbType = "GAUSS_DB"
	case has(":gbase:"):
		dbType = "GBASE"
	case has(":gbasedbt-sqli:") || has(":informix-sqli:"):
		dbType = "GBASE_8S"
	case has(":gbase8s-pg:"):
		dbType = "GBASE8S_PG"
	case has(":gbase8c:"):
		dbType = "GBASE_8C"
	case has(":ch:") || has(":clickhouse:"):
		dbType = "CLICK_HOUSE"
	case has(":oscar:"):
		dbType = "OSCAR"
	case has(":sybase:"):
		dbType = "SYBASE"
	case has(":oceanbase:"):
		dbType = "OCEAN_BASE"
	case has(":highgo:"):
		dbType = "HIGH_GO"
	case has(":cubrid:"):
		dbType = "CUBRID"
	case has(":sundb:"):
		dbType = "SUNDB"
	case has(":sap:"):
		dbType = "SAP_HANA"
	case has(":impala:"):
		dbType = "IMPALA"
	case has(":vertica:"):
		dbType = "VERTICA"
	case has(":xcloud:"):
		dbType = "XCloud"
	case has(":firebirdsql:"):
		dbType = "FIREBIRD"
	case has(":redshift:"):
		dbType = "REDSHIFT"
	case has(":opengauss:"):
		dbType = "OPENGAUSS"
	case has(":taos:") || has(":taos-rs:") || has(":taos-ws:"):
		dbType = "TDENGINE"
	case has(":informix"):
		dbType = "INFORMIX"
	case has(":sinodb"):
		dbType = "SINODB"
	case has(":uxdb:"):
		dbType = "UXDB"
	case has(":trino:"):
		dbType = "TRINO"
	case has(":presto:"):
		dbType = "PRESTO"
	case has(":derby:"):
		dbType = "DERBY"
	case has(":vastbase:"):
		dbType = "VASTBASE"
	case has(":goldendb:"):
		dbType = "GOLDENDB"
	case has(":duckdb:"):
		dbType = "DUCKDB"
	case has(":yasdb:"):
		dbType = "YASDB"
	case has(":hive2:") || has(":inceptor2:"):
		dbType = "HIVE2"
	default:
		dbType = "OTHER"
	}
	switch dbType {
	case "HIGH_GO", "OPENGAUSS", "GAUSS_DB":
		return "POSTGRE_SQL"
	}
	return dbType
}
