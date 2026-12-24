using System.Data;
using System.Data.Common;
using System.Globalization;
using System.Text;
using Microsoft.Data.SqlClient;
using MySqlConnector;
using Npgsql;
using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 数据库句柄工厂：每次调用新建一个 SqlSugarClient（底层连接由各数据库驱动的连接池复用）。
/// SqlSugar 只当查询构造用：不用 CodeFirst、全局过滤器与 AOP 改写；实体属性按 snake_case 映射列名。
/// 方言由主库地址决定（<see cref="FromUrl"/>），业务代码不写方言分支，差异收在 Framework/Db 与 Framework/Tenant 的统一入口。
/// </summary>
public sealed class DbFactory
{
    private readonly string _connectionString;

    /// <summary>MySQL 协议主库的 VERSION()，首次用到时查询（<see cref="IsOceanBaseAsync"/>）。</summary>
    private volatile string? _mySqlVersion;

    public DbFactory(string connectionString, DbDialect dialect = DbDialect.MySql)
    {
        _connectionString = connectionString;
        Dialect = dialect;
    }

    /// <summary>主库方言。</summary>
    public DbDialect Dialect { get; }

    /// <summary>
    /// 按 <c>YUDAO_DATABASE_URL</c> 建工厂：<c>mysql://</c> 用 MySqlConnector，<c>postgres://</c> 或 <c>postgresql://</c> 用 Npgsql，
    /// <c>sqlserver://</c> 用 Microsoft.Data.SqlClient。
    /// </summary>
    public static DbFactory FromUrl(string url, int maxPoolSize)
    {
        var scheme = Uri.TryCreate(url, UriKind.Absolute, out var uri) ? uri.Scheme : "";
        return scheme switch
        {
            "postgres" or "postgresql" => new DbFactory(PostgreSqlConnectionString(url, maxPoolSize), DbDialect.PostgreSql),
            "sqlserver" => new DbFactory(SqlServerConnectionString(url, maxPoolSize), DbDialect.SqlServer),
            _ => new DbFactory(MySqlConnectionString(url, maxPoolSize), DbDialect.MySql),
        };
    }

    /// <summary>
    /// 新建一个数据库句柄。不在事务里时每条语句各取池中连接；在事务里由 <see cref="InTransactionAsync{T}"/> 管理。
    /// </summary>
    public ISqlSugarClient Create() => NewClient(_connectionString, autoClose: true);

    /// <summary>
    /// 新建一个独占一条不进连接池连接的句柄（<see cref="CreateUnpooledConnection"/> 同一连接串）：语句之间不关闭连接，由调用方释放句柄时关闭、
    /// 结束数据库会话。供 <see cref="DbNamedLock"/> 在同一会话里持有 MySQL GET_LOCK 并执行事务。
    /// </summary>
    internal ISqlSugarClient CreateUnpooled() => NewClient(UnpooledConnectionString(), autoClose: false);

    /// <summary>
    /// 测试用：设置后之后新建的句柄在每条语句执行前把 SQL 与参数交给它（集成测试核对实际下发的 SQL）。默认为 null，不挂 AOP。
    /// </summary>
    internal Action<string, SugarParameter[]>? SqlObserver { get; set; }

    private SqlSugarClient NewClient(string connectionString, bool autoClose)
    {
        var client = new SqlSugarClient(new ConnectionConfig
        {
            DbType = Dialect switch
            {
                DbDialect.PostgreSql => SqlSugar.DbType.PostgreSQL,
                DbDialect.SqlServer => SqlSugar.DbType.SqlServer,
                _ => SqlSugar.DbType.MySql,
            },
            ConnectionString = connectionString,
            IsAutoCloseConnection = autoClose,
            InitKeyType = InitKeyType.Attribute,
            ConfigureExternalServices = new ConfigureExternalServices
            {
                EntityService = Dialect == DbDialect.PostgreSql ? MapColumnPostgreSql : MapColumn,
            },
            MoreSettings = new ConnMoreSettings
            {
                // SQL Server 的文本列是 nvarchar，参数与字面量必须按 Unicode 下发，否则中文变成问号
                DisableNvarchar = Dialect != DbDialect.SqlServer,
                IsAutoRemoveDataCache = false,
            },
        });
        if (Dialect is DbDialect.PostgreSql or DbDialect.SqlServer)
        {
            client.Aop.OnExecutingChangeSql = (sql, parameters) =>
            {
                if (Dialect == DbDialect.PostgreSql)
                {
                    RoundDateTimeParameters(parameters);
                }
                else
                {
                    UseDateTime2Parameters(parameters);
                }
                return new KeyValuePair<string, SugarParameter[]>(sql, parameters);
            };
        }
        if (SqlObserver is { } observer)
        {
            client.Aop.OnLogExecuting = (sql, parameters) => observer(sql, parameters);
        }
        return client;
    }

    /// <summary>
    /// PostgreSQL 的 timestamp 精确到微秒：PgJDBC 写 LocalDateTime 时把纳秒四舍五入到微秒（30.123456789 存 30.123457，
    /// 30.9999999 进位成 31），Npgsql 则直接截掉 100 纳秒位。这里在下发前按 PgJDBC 的规则把 DateTime 参数舍入到微秒。
    /// MySQL 方言不全局改写参数。租户到期时间写入前先按 Connector/J 舍入到微秒，再由数据库处理列精度。
    /// </summary>
    internal static void RoundDateTimeParameters(SugarParameter[]? parameters)
    {
        foreach (var parameter in parameters ?? [])
        {
            if (parameter.Value is DateTime value)
            {
                parameter.Value = RoundToMicroseconds(value);
            }
        }
    }

    /// <summary>
    /// SQL Server 的时间列都是 datetime2：参数按 datetime 下发时只精确到 1/300 秒，且不接受 1753 年以前的值，所以改为 datetime2。
    /// </summary>
    internal static void UseDateTime2Parameters(SugarParameter[]? parameters)
    {
        foreach (var parameter in parameters ?? [])
        {
            if (parameter.Value is DateTime)
            {
                parameter.DbType = System.Data.DbType.DateTime2;
            }
        }
    }

    /// <summary>100 纳秒位四舍五入到微秒；进位会越过 DateTime.MaxValue 时改为舍去。</summary>
    public static DateTime RoundToMicroseconds(DateTime value)
    {
        var remainder = value.Ticks % 10;
        if (remainder == 0)
        {
            return value;
        }
        return remainder >= 5 && value.Ticks <= DateTime.MaxValue.Ticks - 10
            ? value.AddTicks(10 - remainder)
            : value.AddTicks(-remainder);
    }

    /// <summary>
    /// 新建一个未打开的主库 ADO 连接（同一连接池），供直接读取元数据（如代码生成读表结构）；由调用方打开与释放。
    /// </summary>
    public DbConnection CreateConnection() => NewConnection(_connectionString);

    /// <summary>
    /// 新建一个未打开、不进连接池的主库 ADO 连接：关闭即结束数据库会话，会话级的锁随之释放（<see cref="DbNamedLock"/>）。
    /// MySqlConnector 归还池中连接时不立即重置会话，池里的空闲连接会继续持有 GET_LOCK，所以这类连接不能进池。
    /// </summary>
    public DbConnection CreateUnpooledConnection() => NewConnection(UnpooledConnectionString());

    private DbConnection NewConnection(string connectionString) => Dialect switch
    {
        DbDialect.PostgreSql => new NpgsqlConnection(connectionString),
        DbDialect.SqlServer => new SqlConnection(connectionString),
        _ => new MySqlConnection(connectionString),
    };

    private string UnpooledConnectionString() => Dialect switch
    {
        DbDialect.PostgreSql => new NpgsqlConnectionStringBuilder(_connectionString) { Pooling = false }.ConnectionString,
        DbDialect.SqlServer => new SqlConnectionStringBuilder(_connectionString) { Pooling = false }.ConnectionString,
        _ => new MySqlConnectionStringBuilder(_connectionString) { Pooling = false }.ConnectionString,
    };

    /// <summary>
    /// 在一个事务里执行：任一步抛出都整体回滚。事务句柄作为参数传给内层 Service 与 Repository，不放进环境上下文。
    /// 返回即表示已提交，调用方在这之后执行清缓存、日志、推送等提交后的副作用。work 抛出时回滚后原样抛出；回滚本身失败（多半是连接已断开）时
    /// 仍抛出 work 的原始异常，未提交的写入由数据库随会话结束回滚。
    /// 不指定隔离级别时 MySqlConnector 固定下发 REPEATABLE READ；Java 不下发，用数据库默认级别，OceanBase 的默认是 READ COMMITTED，在它上面用可重复读
    /// 会在更新「快照之后被别的事务改过的行」时报 6235，所以 OceanBase 改用 READ COMMITTED。
    /// </summary>
    public async Task<T> InTransactionAsync<T>(Func<ISqlSugarClient, Task<T>> work, IsolationLevel isolationLevel = IsolationLevel.Unspecified)
    {
        if (isolationLevel == IsolationLevel.Unspecified && await IsOceanBaseAsync().ConfigureAwait(false))
        {
            isolationLevel = IsolationLevel.ReadCommitted;
        }
        var db = Create();
        try
        {
            if (isolationLevel == IsolationLevel.Unspecified)
            {
                await db.Ado.BeginTranAsync().ConfigureAwait(false);
            }
            else
            {
                await db.Ado.BeginTranAsync(isolationLevel).ConfigureAwait(false);
            }
            T result;
            try
            {
                result = await work(db).ConfigureAwait(false);
            }
            catch
            {
                await RollbackQuietlyAsync(db).ConfigureAwait(false);
                throw;
            }
            await db.Ado.CommitTranAsync().ConfigureAwait(false);
            return result;
        }
        finally
        {
            Release(db);
        }
    }

    /// <summary>主库是否为 OceanBase（MySQL 协议，VERSION() 含 OceanBase）。查到后不再重查，查询失败时抛出、下次再查。</summary>
    internal async Task<bool> IsOceanBaseAsync()
    {
        if (Dialect != DbDialect.MySql)
        {
            return false;
        }
        if (_mySqlVersion is null)
        {
            var connection = CreateConnection();
            await using (connection.ConfigureAwait(false))
            {
                await connection.OpenAsync().ConfigureAwait(false);
                var command = connection.CreateCommand();
                await using (command.ConfigureAwait(false))
                {
                    command.CommandText = "SELECT VERSION()";
                    _mySqlVersion = Convert.ToString(await command.ExecuteScalarAsync().ConfigureAwait(false), CultureInfo.InvariantCulture) ?? "";
                }
            }
        }
        return _mySqlVersion.Contains("OceanBase", StringComparison.Ordinal);
    }

    /// <summary>
    /// 回滚 db 上的事务，成功返回 true。失败（连接或会话已不可用）时不抛出、返回 false：调用方随后抛出原始异常，释放句柄时连接被丢弃，
    /// 未提交的事务由数据库随会话结束回滚。
    /// </summary>
    internal static async Task<bool> RollbackQuietlyAsync(ISqlSugarClient db)
    {
        try
        {
            await db.Ado.RollbackTranAsync().ConfigureAwait(false);
            return true;
        }
#pragma warning disable CA1031 // 回滚失败只能是连接或会话已不可用，原始异常更能说明问题；会话结束时数据库照样回滚
        catch (Exception)
#pragma warning restore CA1031
        {
            return false;
        }
    }

    /// <summary>
    /// 释放事务句柄、归还连接。提交或回滚失败时 SqlSugar 仍挂着事务对象，它的 Dispose 会先在（多半已断开的）连接上再回滚一次：抛出的异常盖住原始错误，
    /// 而且抛出后不再释放连接，MySqlConnector 的这个池位要等 GC 才收回（单连接池时后续取连接全部超时）。先摘掉事务对象再释放：正常结束的连接回到池里，
    /// 已断开的被驱动丢弃；连接完好而事务未结束时，驱动在归还时回滚。
    /// </summary>
    internal static void Release(ISqlSugarClient db)
    {
        db.Ado.Transaction = null;
        db.Dispose();
    }

    private static void MapColumn(System.Reflection.PropertyInfo property, EntityColumnInfo column)
    {
        if (column.DbColumnName == property.Name)
        {
            column.DbColumnName = ToSnakeCase(property.Name);
        }
        if (Nullable.GetUnderlyingType(property.PropertyType) is not null)
        {
            column.IsNullable = true;
        }
    }

    /// <summary>
    /// PostgreSQL 的映射：<c>deleted</c> 在 MySQL 是 <c>bit(1)</c>、在 PostgreSQL 是 <c>int2</c>，实体里统一是 bool，读写与条件经
    /// <see cref="PostgreSqlDeletedConverter"/> 换成 0/1。其余 <c>bit(1)</c> 列在 PostgreSQL 是 <c>bool</c>，<c>tinyint</c> 是 <c>int2</c>，
    /// 驱动直接读写。
    /// </summary>
    private static void MapColumnPostgreSql(System.Reflection.PropertyInfo property, EntityColumnInfo column)
    {
        MapColumn(property, column);
        if (column.DbColumnName == "deleted" && property.PropertyType == typeof(bool))
        {
            column.SqlParameterDbType = typeof(PostgreSqlDeletedConverter);
        }
    }

    internal static string ToSnakeCase(string name)
    {
        var builder = new StringBuilder(name.Length + 8);
        for (var i = 0; i < name.Length; i++)
        {
            var c = name[i];
            if (char.IsUpper(c))
            {
                if (i > 0)
                {
                    builder.Append('_');
                }
                builder.Append(char.ToLowerInvariant(c));
            }
            else
            {
                builder.Append(c);
            }
        }
        return builder.ToString();
    }

    /// <summary>
    /// 把 <c>mysql://用户:密码@主机:端口/库名</c> 转成 MySqlConnector 连接串。解析失败时只报固定的格式说明，
    /// 不回显原地址（避免把密码写进日志）。
    /// </summary>
    public static string MySqlConnectionString(string url, int maxPoolSize)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme != "mysql"
            || string.IsNullOrEmpty(uri.Host) || uri.AbsolutePath.Length <= 1)
        {
            throw new FormatException(UrlFormatMessage);
        }
        var userInfo = uri.UserInfo.Split(':', 2);
        var builder = new MySqlConnectionStringBuilder
        {
            Server = uri.Host,
            Port = uri.IsDefaultPort || uri.Port < 0 ? 3306u : (uint)uri.Port,
            Database = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/')),
            UserID = Uri.UnescapeDataString(userInfo[0]),
            Password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : "",
            CharacterSet = "utf8mb4",
            TreatTinyAsBoolean = false,
            AllowUserVariables = true,
            Pooling = true,
            MaximumPoolSize = (uint)maxPoolSize,
            MinimumPoolSize = 0,
            ConvertZeroDateTime = true,
            SslMode = MySqlSslMode.Preferred,
            // UPDATE 返回匹配行数（found rows，同 MySQL Connector/J 默认的 useAffectedRows=false）。这里显式写出、钉死
            // MySqlConnector 的默认值：用户修改按 0 行判断范围外，同一秒内重复提交相同值时匹配行也要算 1
            UseAffectedRows = false,
        };
        return builder.ConnectionString;
    }

    /// <summary>
    /// 把 <c>postgres://</c>（或 <c>postgresql://</c>）<c>用户:密码@主机:端口/库名[?参数]</c> 转成 Npgsql 连接串。参数只认
    /// <c>sslmode</c>（libpq 的取值，默认 prefer）、<c>application_name</c> 与 <c>pooling</c>（默认 true），其它参数启动失败、不静默忽略。
    /// PostgreSQL 的 UPDATE 本来就返回匹配的行数（值不变也算），与 MySQL 侧的 found rows 一致。
    /// </summary>
    public static string PostgreSqlConnectionString(string url, int maxPoolSize)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme is not ("postgres" or "postgresql")
            || string.IsNullOrEmpty(uri.Host) || uri.AbsolutePath.Length <= 1)
        {
            throw new FormatException(UrlFormatMessage);
        }
        var userInfo = uri.UserInfo.Split(':', 2);
        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = uri.Host,
            Port = uri.IsDefaultPort || uri.Port < 0 ? 5432 : uri.Port,
            Database = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/')),
            Username = Uri.UnescapeDataString(userInfo[0]),
            Password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : "",
            Pooling = true,
            MaxPoolSize = maxPoolSize,
            MinPoolSize = 0,
            SslMode = SslMode.Prefer,
        };
        foreach (var pair in uri.Query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var eq = pair.IndexOf('=', StringComparison.Ordinal);
            var name = Uri.UnescapeDataString(eq < 0 ? pair : pair[..eq]);
            var value = eq < 0 ? "" : Uri.UnescapeDataString(pair[(eq + 1)..].Replace('+', ' '));
            switch (name)
            {
                case "sslmode":
                    builder.SslMode = value switch
                    {
                        "disable" => SslMode.Disable,
                        "allow" => SslMode.Allow,
                        "prefer" => SslMode.Prefer,
                        "require" => SslMode.Require,
                        "verify-ca" => SslMode.VerifyCA,
                        "verify-full" => SslMode.VerifyFull,
                        _ => throw new FormatException("YUDAO_DATABASE_URL 的 sslmode 只能是 disable、allow、prefer、require、verify-ca、verify-full"),
                    };
                    break;
                case "pooling":
                    // openGauss 5 不支持 Npgsql 复用连接前执行的 DISCARD ALL，可显式关闭连接池。
                    builder.Pooling = value switch
                    {
                        "true" => true,
                        "false" => false,
                        _ => throw new FormatException("YUDAO_DATABASE_URL 的 pooling 只能是 true、false"),
                    };
                    break;
                case "application_name":
                    builder.ApplicationName = value;
                    break;
                default:
                    throw new FormatException("YUDAO_DATABASE_URL 的 PostgreSQL 参数只支持 sslmode、application_name、pooling");
            }
        }
        return builder.ConnectionString;
    }

    /// <summary>
    /// 把 <c>sqlserver://用户:密码@主机:端口/库名[?参数]</c> 转成 SqlClient 连接串。参数只认 <c>encrypt</c>、<c>trustServerCertificate</c>
    /// （mssql-jdbc 的同名参数，默认 true、false：加密并校验证书）与 <c>applicationName</c>，其它参数启动失败、不静默忽略。
    /// </summary>
    public static string SqlServerConnectionString(string url, int maxPoolSize)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme != "sqlserver"
            || string.IsNullOrEmpty(uri.Host) || uri.AbsolutePath.Length <= 1)
        {
            throw new FormatException(UrlFormatMessage);
        }
        var userInfo = uri.UserInfo.Split(':', 2);
        var builder = new SqlConnectionStringBuilder
        {
            DataSource = string.Create(System.Globalization.CultureInfo.InvariantCulture, $"tcp:{uri.DnsSafeHost},{(uri.Port < 0 ? 1433 : uri.Port)}"),
            InitialCatalog = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/')),
            UserID = Uri.UnescapeDataString(userInfo[0]),
            Password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : "",
            Pooling = true,
            MaxPoolSize = maxPoolSize,
            MinPoolSize = 0,
            Encrypt = SqlConnectionEncryptOption.Mandatory,
        };
        foreach (var pair in uri.Query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var eq = pair.IndexOf('=', StringComparison.Ordinal);
            var name = Uri.UnescapeDataString(eq < 0 ? pair : pair[..eq]);
            var value = eq < 0 ? "" : Uri.UnescapeDataString(pair[(eq + 1)..].Replace('+', ' '));
            switch (name)
            {
                case "encrypt":
                    builder.Encrypt = ParseSwitch(name, value) ? SqlConnectionEncryptOption.Mandatory : SqlConnectionEncryptOption.Optional;
                    break;
                case "trustServerCertificate":
                    builder.TrustServerCertificate = ParseSwitch(name, value);
                    break;
                case "applicationName":
                    builder.ApplicationName = value;
                    break;
                default:
                    throw new FormatException("YUDAO_DATABASE_URL 的 SQL Server 参数只支持 encrypt、trustServerCertificate、applicationName");
            }
        }
        return builder.ConnectionString;
    }

    private static bool ParseSwitch(string name, string value) => value switch
    {
        "true" => true,
        "false" => false,
        _ => throw new FormatException($"YUDAO_DATABASE_URL 的 {name} 只能是 true、false"),
    };

    private const string UrlFormatMessage =
        "YUDAO_DATABASE_URL 格式应为 mysql://用户:密码@主机:端口/库名、postgres://用户:密码@主机:端口/库名[?sslmode=…] "
        + "或 sqlserver://用户:密码@主机:端口/库名[?encrypt=…&trustServerCertificate=…]";
}

/// <summary>主库方言。</summary>
public enum DbDialect
{
    MySql,
    PostgreSql,
    SqlServer,
}

/// <summary>
/// PostgreSQL 的 <c>deleted</c>（int2）与实体 bool 互转：写入、条件参数为 0/1，读取非 0 为 true。参数名带进程内递增序号，
/// 同一语句里多次出现（如逻辑删除的 SET 与 WHERE）也不重名。
/// </summary>
internal sealed class PostgreSqlDeletedConverter : ISugarDataConverter
{
    private static long _sequence;

    public SugarParameter ParameterConverter<T>(object columnValue, int columnIndex)
    {
        var value = columnValue is bool flag ? (short)(flag ? 1 : 0) : columnValue;
        var name = "@DeletedPg" + Interlocked.Increment(ref _sequence).ToString(System.Globalization.CultureInfo.InvariantCulture);
        return new SugarParameter(name, value) { DbType = System.Data.DbType.Int16 };
    }

    public T QueryConverter<T>(IDataRecord dr, int i) =>
        (T)(object)(!dr.IsDBNull(i) && Convert.ToInt64(dr.GetValue(i), System.Globalization.CultureInfo.InvariantCulture) != 0);
}
