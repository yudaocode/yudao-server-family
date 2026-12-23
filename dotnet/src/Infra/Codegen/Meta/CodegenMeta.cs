using System.Data.Common;
using System.Text.RegularExpressions;
using Yudao.Module.Infra.DataSource;

namespace Yudao.Module.Infra.Codegen.Meta;

/// <summary>表（名称与注释）。</summary>
internal sealed record DbTable(string Name, string Comment);

/// <summary>字段，对应 Generator TableField 里代码生成用到的部分。</summary>
/// <param name="JdbcType">JdbcType#name()，如 BIGINT、VARCHAR。</param>
/// <param name="JavaType">DbColumnType#getType()，如 Long、String。</param>
internal sealed record DbField(string Name, string JdbcType, string JavaType, string PropertyName, bool Nullable, bool KeyFlag, string Comment);

/// <summary>表结构，对应 Generator TableInfo。</summary>
internal sealed record DbTableInfo(string Name, string Comment, bool HavePrimaryKey, IReadOnlyList<DbField> Fields);

/// <summary>
/// 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData），规则同 Go
/// <c>internal/infra/codegen/meta.go</c>。MySQL 经 information_schema 读当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J
/// （useInformationSchema、tinyInt1isBit、yearIsDateType）报告的一致；PostgreSQL 经 pg_catalog 读当前 schema 的普通表与分区表，
/// JDBC 类型名按 pgjdbc 42.7.14 getColumns。Java 类型按 Generator TypeRegistry（DateType.TIME_PACK）换算；SQL Server 另有一套
/// 规则（<see cref="SqlServerJavaType"/>），读系统视图。
/// </summary>
internal sealed class CodegenMetaReader(DbConnection connection, string kind)
{
    /// <summary>列表时排除的表名（Java StrategyConfig.addExclude）：工作流、定时任务、Oracle 系统表与带 <c>$</c> 的表。</summary>
    internal static readonly string[] ExcludeTables =
    [
        @"ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+",
        @"IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+",
        @"[\S\s]+\$[\S\s]+|[\S\s]+\$",
    ];

    private bool IsPostgres => kind == JdbcUrl.PostgreSql;

    /// <summary>DatabaseMetaDataWrapper#formatComment：空白注释为空串，<c>\r\n</c> 换成制表符。</summary>
    internal static string FormatComment(string? comment) =>
        comment is null || comment.Trim().Length == 0 ? "" : comment.Replace("\r\n", "\t", StringComparison.Ordinal);

    /// <summary>StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当 Java 正则全匹配；.NET 解析不了的写法按不匹配处理。</summary>
    internal static bool TableNameMatches(string pattern, string table)
    {
        if (CodegenNaming.EqualsIgnoreCase(pattern, table))
        {
            return true;
        }
        try
        {
            return Regex.IsMatch(table, "^(?:" + pattern + ")$", RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));
        }
        catch (ArgumentException)
        {
            return false;
        }
        catch (RegexMatchTimeoutException)
        {
            return false;
        }
    }

    /// <summary>
    /// 导入时 <paramref name="name"/> 是否选中该表：StrategyConfig.Builder#addInclude(String) 按逗号拆开（<c>String#split</c>，去掉末尾的空段），
    /// 任一段匹配即选中；只有逗号时没有任何条件，全部选中。
    /// </summary>
    internal static bool IncludeMatches(string name, string table)
    {
        var names = name.TrimEnd(',');
        return names.Length == 0 || names.Split(',').Any(pattern => TableNameMatches(pattern, table));
    }

    /// <summary>MySQL 列的 JDBC 类型名（Connector/J MysqlType 对应的 java.sql.Types）。</summary>
    internal static string MySqlJdbcType(string dataType, string columnType) => dataType switch
    {
        "bit" => "BIT",
        "tinyint" => columnType.StartsWith("tinyint(1)", StringComparison.Ordinal) ? "BIT" : "TINYINT",
        "smallint" => "SMALLINT",
        "mediumint" or "int" or "integer" => "INTEGER",
        "bigint" => "BIGINT",
        "float" => "REAL",
        "double" or "real" => "DOUBLE",
        "decimal" or "numeric" => "DECIMAL",
        "date" or "year" => "DATE",
        "datetime" or "timestamp" => "TIMESTAMP",
        "time" => "TIME",
        "char" or "enum" or "set" => "CHAR",
        "varchar" or "tinytext" => "VARCHAR",
        "text" or "mediumtext" or "longtext" or "json" => "LONGVARCHAR",
        "binary" => "BINARY",
        "varbinary" or "tinyblob" => "VARBINARY",
        "blob" or "mediumblob" or "longblob" => "LONGVARBINARY",
        "geometry" or "point" or "linestring" or "polygon" or "multipoint" or "multilinestring" or "multipolygon"
            or "geometrycollection" or "geomcollection" => "BINARY",
        _ => "OTHER",
    };

    /// <summary>Generator TypeRegistry#getColumnType（DateType.TIME_PACK）。</summary>
    internal static string JavaTypeOf(string jdbcType, long length, long scale) => jdbcType switch
    {
        "BIT" => length > 1 ? "byte[]" : "Boolean",
        "BOOLEAN" => "Boolean",
        "TINYINT" => "Byte",
        "SMALLINT" => "Short",
        "INTEGER" => "Integer",
        "BIGINT" => "Long",
        "FLOAT" or "REAL" or "DOUBLE" => "Double",
        "DECIMAL" or "NUMERIC" => scale > 0 || length > 18 ? "BigDecimal" : length > 9 ? "Long" : length > 4 ? "Integer" : "Short",
        "DATE" => "LocalDate",
        "TIME" => "LocalTime",
        "TIMESTAMP" => "LocalDateTime",
        "CHAR" or "VARCHAR" or "LONGVARCHAR" or "NCHAR" or "NVARCHAR" or "LONGNVARCHAR" or "CLOB" or "NCLOB" => "String",
        "BINARY" or "VARBINARY" or "LONGVARBINARY" or "BLOB" => "byte[]",
        _ => "Object",
    };

    /// <summary>PostgreSQL 列的 JDBC 类型名（pgjdbc getColumns 的 DATA_TYPE）：域、复合、枚举按 typtype，数组按 typcategory，其余按内置类型名。</summary>
    internal static string PostgresJdbcType(string typeName, string typtype, string category)
    {
        switch (typtype)
        {
            case "c":
                return "STRUCT";
            case "d":
                return "DISTINCT";
            case "e":
                return "VARCHAR";
        }
        if (category == "A")
        {
            return "ARRAY";
        }
        return typeName switch
        {
            "int2" => "SMALLINT",
            "int4" => "INTEGER",
            "int8" or "oid" => "BIGINT",
            "money" or "float8" => "DOUBLE",
            "numeric" => "NUMERIC",
            "float4" => "REAL",
            "char" or "bpchar" => "CHAR",
            "varchar" or "text" or "name" => "VARCHAR",
            "bytea" => "BINARY",
            "bool" or "bit" => "BIT",
            "date" => "DATE",
            "time" or "timetz" => "TIME",
            "timestamp" or "timestamptz" => "TIMESTAMP",
            "xml" => "SQLXML",
            _ => "OTHER",
        };
    }

    /// <summary>pgjdbc 的 COLUMN_SIZE、DECIMAL_DIGITS 中用到的部分：bool 长度 1，bit(n) 为 n，numeric(p,s) 为 (p, s)，其余为 0。</summary>
    internal static (long Length, long Scale) PostgresLength(string typeName, long typmod)
    {
        if (typeName == "bool")
        {
            return (1, 0);
        }
        if (typeName == "bit")
        {
            return (Math.Max(typmod, 0), 0);
        }
        if (typeName == "numeric" && typmod >= 4)
        {
            typmod -= 4;
            return ((typmod >> 16) & 0xffff, typmod & 0xffff);
        }
        return (0, 0);
    }

    /// <summary>
    /// SQL Server 列的 JDBC 类型名：mssql-jdbc getColumns 的 DATA_TYPE（sp_columns_100 的 ODBC 3 类型经 DataTypeFilter 换算）。
    /// </summary>
    internal static string SqlServerJdbcType(string typeName) => typeName switch
    {
        "bit" => "BIT",
        "tinyint" => "TINYINT",
        "smallint" => "SMALLINT",
        "int" => "INTEGER",
        "bigint" => "BIGINT",
        "real" => "REAL",
        "float" => "DOUBLE",
        "decimal" or "money" or "smallmoney" => "DECIMAL",
        "numeric" => "NUMERIC",
        "date" => "DATE",
        "time" => "TIME",
        "datetime" or "datetime2" or "smalldatetime" => "TIMESTAMP",
        "datetimeoffset" => "DATETIMEOFFSET",
        "char" or "uniqueidentifier" => "CHAR",
        "varchar" => "VARCHAR",
        "text" => "LONGVARCHAR",
        "nchar" => "NCHAR",
        "nvarchar" => "NVARCHAR",
        "ntext" or "xml" => "LONGNVARCHAR",
        "binary" or "timestamp" => "BINARY",
        "varbinary" => "VARBINARY",
        "image" => "LONGVARBINARY",
        _ => "OTHER",
    };

    /// <summary>
    /// SQL Server 列的 Java 类型：Java 在 SQL Server 上改用 Generator 的 SQLQuery，按类型名依次匹配（<c>SqlServerTypeConvert</c>，
    /// DateType.TIME_PACK），与其它库按 JDBC 类型换算不同：smallint、tinyint 都是 Integer，decimal、numeric 是 Double，float、real 是 Float，
    /// 行版本 timestamp 因名称含 time 是 LocalDateTime。生成的 C# 属性对 BigDecimal、Double、Float 一律用 decimal，存取不丢精度。
    /// </summary>
    internal static string SqlServerJavaType(string typeName)
    {
        bool Has(string text) => typeName.Contains(text, StringComparison.Ordinal);
        return Has("char") || Has("xml") || Has("text") ? "String"
            : Has("bigint") ? "Long"
            : Has("int") ? "Integer"
            : Has("date") || Has("time") ? typeName switch { "date" => "LocalDate", "time" => "LocalTime", _ => "LocalDateTime" }
            : Has("bit") ? "Boolean"
            : Has("decimal") || Has("numeric") ? "Double"
            : Has("money") ? "BigDecimal"
            : Has("binary") || Has("image") ? "byte[]"
            : Has("float") || Has("real") ? "Float"
            : "String";
    }

    /// <summary>
    /// 当前库的全部普通表，不排除任何表。SQL Server 照 Generator 的 SqlServerQuery 连视图一起读，再去掉注释含 VIEW 的
    /// （SQLQuery 的 skipView 只看注释）。
    /// </summary>
    private async Task<List<DbTable>> AllTablesAsync()
    {
        var sql = kind switch
        {
            JdbcUrl.PostgreSql => "SELECT c.relname::text, obj_description(c.oid, 'pg_class') FROM pg_catalog.pg_class c "
                + "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')",
            JdbcUrl.SqlServer => "SELECT CAST(so.name AS nvarchar(500)), CAST(sep.value AS nvarchar(500)) FROM sysobjects so "
                + "LEFT JOIN sys.extended_properties sep ON sep.major_id = so.id AND sep.minor_id = 0 WHERE so.xtype = 'U' OR so.xtype = 'V'",
            _ => "SELECT CAST(TABLE_NAME AS CHAR), CAST(TABLE_COMMENT AS CHAR) FROM information_schema.TABLES "
                + "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'",
        };
        var tables = new List<DbTable>();
        await using var command = Command(sql);
        await using var reader = await command.ExecuteReaderAsync().ConfigureAwait(false);
        while (await reader.ReadAsync().ConfigureAwait(false))
        {
            var comment = FormatComment(await reader.IsDBNullAsync(1).ConfigureAwait(false) ? null : reader.GetString(1));
            if (kind != JdbcUrl.SqlServer || !comment.Contains("VIEW", StringComparison.OrdinalIgnoreCase))
            {
                tables.Add(new DbTable(reader.GetString(0), comment));
            }
        }
        return tables;
    }

    private DbCommand Command(string sql, string? table = null)
    {
        var command = connection.CreateCommand();
#pragma warning disable CA2100 // SQL 是固定文本，表名以参数传入
        command.CommandText = sql;
#pragma warning restore CA2100
        if (table is not null)
        {
            var parameter = command.CreateParameter();
            parameter.ParameterName = IsPostgres ? "p0" : "@p0";
            parameter.Value = table;
            command.Parameters.Add(parameter);
        }
        return command;
    }

    /// <summary>Java Comparator.comparing(TableInfo::getName)：按 String#compareTo 稳定排序。</summary>
    private static List<DbTable> SortByName(IEnumerable<DbTable> tables) =>
        [.. tables.OrderBy(table => table.Name, StringComparer.Ordinal)];

    /// <summary>DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读字段）。</summary>
    public async Task<List<DbTable>> ListTablesAsync()
    {
        var all = await AllTablesAsync().ConfigureAwait(false);
        return SortByName(all.Where(table => !ExcludeTables.Any(pattern => TableNameMatches(pattern, table.Name))));
    }

    /// <summary>
    /// DatabaseTableServiceImpl#getTable：按名匹配（<see cref="IncludeMatches"/>）后排序取第一张，没有时为 null。
    /// 名字为 null 或空串时 Java 不加 include、改加列表的 exclude（<c>StrUtil.isNotEmpty(name)</c>），取排除系统表后的第一张。
    /// </summary>
    public async Task<DbTableInfo?> GetTableAsync(string? name)
    {
        var matched = string.IsNullOrEmpty(name)
            ? await ListTablesAsync().ConfigureAwait(false)
            : SortByName((await AllTablesAsync().ConfigureAwait(false)).Where(table => IncludeMatches(name, table.Name)));
        if (matched.Count == 0)
        {
            return null;
        }
        var table = matched[0];
        var columns = await (kind switch
        {
            JdbcUrl.PostgreSql => PostgresFieldsAsync(table.Name),
            JdbcUrl.SqlServer => SqlServerFieldsAsync(table.Name),
            _ => MySqlFieldsAsync(table.Name),
        }).ConfigureAwait(false);
        // Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）
        var fields = new List<DbField>();
        foreach (var field in columns)
        {
            var index = fields.FindIndex(it => CodegenNaming.ToLower(it.Name) == CodegenNaming.ToLower(field.Name));
            if (index >= 0)
            {
                fields[index] = field;
            }
            else
            {
                fields.Add(field);
            }
        }
        return new DbTableInfo(table.Name, table.Comment, fields.Any(field => field.KeyFlag), fields);
    }

    private async Task<List<DbField>> MySqlFieldsAsync(string table)
    {
        var keys = new HashSet<string>(StringComparer.Ordinal);
        await using (var keyCommand = Command("SELECT CAST(COLUMN_NAME AS CHAR) FROM information_schema.KEY_COLUMN_USAGE "
                         + "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @p0 AND CONSTRAINT_NAME = 'PRIMARY'", table))
        {
            await using var keyReader = await keyCommand.ExecuteReaderAsync().ConfigureAwait(false);
            while (await keyReader.ReadAsync().ConfigureAwait(false))
            {
                keys.Add(keyReader.GetString(0));
            }
        }
        var fields = new List<DbField>();
        await using var command = Command("SELECT CAST(COLUMN_NAME AS CHAR), CAST(DATA_TYPE AS CHAR), CAST(COLUMN_TYPE AS CHAR), "
            + "CAST(IS_NULLABLE AS CHAR), CAST(COLUMN_COMMENT AS CHAR), CAST(NUMERIC_PRECISION AS SIGNED), CAST(NUMERIC_SCALE AS SIGNED) "
            + "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @p0 ORDER BY ORDINAL_POSITION", table);
        await using var reader = await command.ExecuteReaderAsync().ConfigureAwait(false);
        while (await reader.ReadAsync().ConfigureAwait(false))
        {
            var name = reader.GetString(0);
            var dataType = CodegenNaming.ToLower(reader.GetString(1));
            var columnType = CodegenNaming.ToLower(reader.GetString(2));
            var jdbcType = MySqlJdbcType(dataType, columnType);
            var length = await reader.IsDBNullAsync(5).ConfigureAwait(false) ? 0 : reader.GetInt64(5);
            var scale = await reader.IsDBNullAsync(6).ConfigureAwait(false) ? 0 : reader.GetInt64(6);
            if (jdbcType == "BIT" && dataType == "tinyint")
            {
                length = 1;
            }
            fields.Add(new DbField(name, jdbcType, JavaTypeOf(jdbcType, length, scale), CodegenNaming.UnderlineToCamel(name),
                reader.GetString(3) == "YES", keys.Contains(name), FormatComment(await reader.IsDBNullAsync(4).ConfigureAwait(false) ? null : reader.GetString(4))));
        }
        return fields;
    }

    /// <summary>PostgreSQL 表（当前 schema）的字段，按列顺序；跳过已删除的列，非空包括域上的 NOT NULL（同 pgjdbc）。</summary>
    private async Task<List<DbField>> PostgresFieldsAsync(string table)
    {
        var fields = new List<DbField>();
        await using var command = Command("SELECT a.attname::text, t.typname::text, t.typtype::text, t.typcategory::text, "
            + "a.atttypmod, (a.attnotnull OR (t.typtype = 'd' AND t.typnotnull)), col_description(c.oid, a.attnum), "
            + "EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indrelid = c.oid AND i.indisprimary AND a.attnum = ANY (i.indkey)) "
            + "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            + "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid JOIN pg_catalog.pg_type t ON t.oid = a.atttypid "
            + "WHERE n.nspname = current_schema() AND c.relname = @p0 AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum", table);
        await using var reader = await command.ExecuteReaderAsync().ConfigureAwait(false);
        while (await reader.ReadAsync().ConfigureAwait(false))
        {
            var name = reader.GetString(0);
            var typeName = reader.GetString(1);
            var jdbcType = PostgresJdbcType(typeName, reader.GetString(2), reader.GetString(3));
            var (length, scale) = PostgresLength(typeName, reader.GetInt32(4));
            fields.Add(new DbField(name, jdbcType, JavaTypeOf(jdbcType, length, scale), CodegenNaming.UnderlineToCamel(name),
                !reader.GetBoolean(5), reader.GetBoolean(7), FormatComment(await reader.IsDBNullAsync(6).ConfigureAwait(false) ? null : reader.GetString(6))));
        }
        return fields;
    }

    /// <summary>SQL Server 表的字段，按列顺序；注释取 MS_Description 等扩展属性（同 SqlServerQuery，不按属性名过滤）。</summary>
    private async Task<List<DbField>> SqlServerFieldsAsync(string table)
    {
        var fields = new List<DbField>();
        await using var command = Command("SELECT b.name, t.name, b.is_nullable, CAST(c.value AS nvarchar(500)), "
            + "CASE WHEN EXISTS (SELECT 1 FROM sys.indexes i JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id "
            + "WHERE i.object_id = b.object_id AND i.is_primary_key = 1 AND k.column_id = b.column_id) THEN 1 ELSE 0 END "
            + "FROM sys.objects a JOIN sys.columns b ON b.object_id = a.object_id JOIN sys.types t ON t.user_type_id = b.user_type_id "
            + "LEFT JOIN sys.extended_properties c ON c.class = 1 AND c.major_id = b.object_id AND c.minor_id = b.column_id "
            + "WHERE a.type IN ('U', 'V') AND a.name = @p0 AND t.name <> 'sysname' ORDER BY b.column_id", table);
        await using var reader = await command.ExecuteReaderAsync().ConfigureAwait(false);
        while (await reader.ReadAsync().ConfigureAwait(false))
        {
            var name = reader.GetString(0);
            var typeName = CodegenNaming.ToLower(reader.GetString(1));
            fields.Add(new DbField(name, SqlServerJdbcType(typeName), SqlServerJavaType(typeName), CodegenNaming.UnderlineToCamel(name),
                reader.GetBoolean(2), reader.GetInt32(4) == 1,
                FormatComment(await reader.IsDBNullAsync(3).ConfigureAwait(false) ? null : reader.GetString(3))));
        }
        return fields;
    }

    /// <summary>
    /// yudao JdbcUtils#getDbType（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL），结果是 DbType 枚举名。
    /// </summary>
    internal static string DbTypeOfUrl(string url)
    {
        url = url.Trim().ToLowerInvariant();
        bool Has(string needle) => url.Contains(needle, StringComparison.Ordinal);
        bool Matches(string pattern) => Regex.IsMatch(url, pattern, RegexOptions.CultureInvariant);
        var dbType =
            Has(":mysql:") || Has(":cobar:") ? "MYSQL"
            : Has(":mariadb:") ? "MARIADB"
            : Has(":oracle:") ? "ORACLE"
            : Has(":polardb:") || Has(":polardb2:") ? "POLARDB"
            : Has(":sqlserver:") || Has(":microsoft:") ? (Has(":jtds") ? "SQL_SERVER2005" : "SQL_SERVER")
            : Has(":postgresql:") ? "POSTGRE_SQL"
            : Has(":hsqldb:") ? "HSQL"
            : Has(":db2:") ? "DB2"
            : Has(":sqlite:") ? "SQLITE"
            : Has(":h2:") ? "H2"
            : Has(":lealone:") ? "LEALONE"
            : Matches(@":dm\d*:") ? "DM"
            : Has(":xugu:") ? "XU_GU"
            : Matches(@":kingbase\d*:") ? "KINGBASE_ES"
            : Has(":phoenix:") ? "PHOENIX"
            : Has(":zenith:") ? "GAUSS"
            : Has(":gaussdb:") ? "GAUSS_DB"
            : Has(":gbase:") ? "GBASE"
            : Has(":gbasedbt-sqli:") || Has(":informix-sqli:") ? "GBASE_8S"
            : Has(":gbase8s-pg:") ? "GBASE8S_PG"
            : Has(":gbase8c:") ? "GBASE_8C"
            : Has(":ch:") || Has(":clickhouse:") ? "CLICK_HOUSE"
            : Has(":oscar:") ? "OSCAR"
            : Has(":sybase:") ? "SYBASE"
            : Has(":oceanbase:") ? "OCEAN_BASE"
            : Has(":highgo:") ? "HIGH_GO"
            : Has(":cubrid:") ? "CUBRID"
            : Has(":sundb:") ? "SUNDB"
            : Has(":sap:") ? "SAP_HANA"
            : Has(":impala:") ? "IMPALA"
            : Has(":vertica:") ? "VERTICA"
            : Has(":xcloud:") ? "XCloud"
            : Has(":firebirdsql:") ? "FIREBIRD"
            : Has(":redshift:") ? "REDSHIFT"
            : Has(":opengauss:") ? "OPENGAUSS"
            : Has(":taos:") || Has(":taos-rs:") || Has(":taos-ws:") ? "TDENGINE"
            : Has(":informix") ? "INFORMIX"
            : Has(":sinodb") ? "SINODB"
            : Has(":uxdb:") ? "UXDB"
            : Has(":trino:") ? "TRINO"
            : Has(":presto:") ? "PRESTO"
            : Has(":derby:") ? "DERBY"
            : Has(":vastbase:") ? "VASTBASE"
            : Has(":goldendb:") ? "GOLDENDB"
            : Has(":duckdb:") ? "DUCKDB"
            : Has(":yasdb:") ? "YASDB"
            : Has(":hive2:") || Has(":inceptor2:") ? "HIVE2"
            : "OTHER";
        return dbType is "HIGH_GO" or "OPENGAUSS" or "GAUSS_DB" ? "POSTGRE_SQL" : dbType;
    }
}
