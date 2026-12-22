package codegen

import (
	"context"
	"database/sql"
	"strings"
)

// SQL Server 的表结构读取。Java 对它单独使用 SQLQuery（DatabaseTableServiceImpl），表与字段来自 Generator 3.5.18.1 的
// SqlServerQuery，Java 类型按 SqlServerTypeConvert 由类型名换算，JDBC 类型名来自 mssql-jdbc 的 getColumns。

// sqlServerTables SqlServerQuery#tablesSql：普通表与视图。enableSkipView 只跳过注释含 VIEW 的，没有注释的视图照样列出。
const sqlServerTables = "SELECT o.name, CAST(p.value AS nvarchar(500)) FROM sys.objects o " +
	"LEFT JOIN sys.extended_properties p ON p.major_id = o.object_id AND p.minor_id = 0 AND p.class = 1 " +
	"WHERE o.type IN ('U', 'V') AND UPPER(COALESCE(CAST(p.value AS nvarchar(500)), '')) NOT LIKE '%VIEW%'"

// sqlServerJDBCType SQL Server 列的 JDBC 类型名。
func sqlServerJDBCType(typeName string) string {
	switch typeName {
	case "bit":
		return "BIT"
	case "tinyint":
		return "TINYINT"
	case "smallint":
		return "SMALLINT"
	case "int":
		return "INTEGER"
	case "bigint":
		return "BIGINT"
	case "real":
		return "REAL"
	case "float":
		return "DOUBLE"
	case "decimal", "money", "smallmoney":
		return "DECIMAL"
	case "numeric":
		return "NUMERIC"
	case "date":
		return "DATE"
	case "time":
		return "TIME"
	case "datetime", "datetime2", "smalldatetime":
		return "TIMESTAMP"
	case "datetimeoffset":
		return "DATETIMEOFFSET"
	case "char", "uniqueidentifier":
		return "CHAR"
	case "varchar":
		return "VARCHAR"
	case "text":
		return "LONGVARCHAR"
	case "nchar":
		return "NCHAR"
	case "nvarchar":
		return "NVARCHAR"
	case "ntext", "xml":
		return "LONGNVARCHAR"
	case "binary", "timestamp":
		return "BINARY"
	case "varbinary":
		return "VARBINARY"
	case "image":
		return "LONGVARBINARY"
	default:
		return "OTHER"
	}
}

// sqlServerJavaType SqlServerTypeConvert#processTypeConvert（DateType.TIME_PACK）：按顺序匹配类型名包含的文字。
func sqlServerJavaType(typeName string) string {
	contains := func(parts ...string) bool {
		for _, part := range parts {
			if strings.Contains(typeName, part) {
				return true
			}
		}
		return false
	}
	switch {
	case contains("char", "xml", "text"):
		return "String"
	case contains("bigint"):
		return "Long"
	case contains("int"):
		return "Integer"
	case typeName == "date":
		return "LocalDate"
	case typeName == "time":
		return "LocalTime"
	case contains("date", "time"):
		return "LocalDateTime"
	case contains("bit"):
		return "Boolean"
	case contains("decimal", "numeric"):
		return "Double"
	case contains("money"):
		return "BigDecimal"
	case contains("binary", "image"):
		return "byte[]"
	case contains("float", "real"):
		return "Float"
	default:
		return "String"
	}
}

// sqlServerFields SQL Server 表的字段，按列顺序。
func (r metaReader) sqlServerFields(ctx context.Context, table string) ([]dbField, error) {
	rows, err := r.conn.QueryContext(ctx, "SELECT c.name, t.name, c.is_nullable, CAST(p.value AS nvarchar(500)), "+
		"CAST(CASE WHEN EXISTS (SELECT 1 FROM sys.indexes i JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id "+
		"WHERE i.object_id = c.object_id AND i.is_primary_key = 1 AND k.column_id = c.column_id) THEN 1 ELSE 0 END AS bit) "+
		"FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id "+
		"LEFT JOIN sys.extended_properties p ON p.major_id = c.object_id AND p.minor_id = c.column_id AND p.class = 1 "+
		"WHERE c.object_id = OBJECT_ID(QUOTENAME(@p1)) AND t.name <> 'sysname' ORDER BY c.column_id", table)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var fields []dbField
	for rows.Next() {
		var name, typeName string
		var nullable, keyFlag bool
		var comment sql.NullString
		if err := rows.Scan(&name, &typeName, &nullable, &comment, &keyFlag); err != nil {
			return nil, err
		}
		typeName = strings.ToLower(typeName)
		fields = append(fields, dbField{
			Name: name, JDBCType: sqlServerJDBCType(typeName), JavaType: sqlServerJavaType(typeName),
			PropertyName: underlineToCamel(name), Nullable: nullable, KeyFlag: keyFlag, Comment: formatComment(comment),
		})
	}
	return fields, rows.Err()
}
