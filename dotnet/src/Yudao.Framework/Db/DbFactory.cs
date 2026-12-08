using System.Data;
using System.Text;
using MySqlConnector;
using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 数据库句柄工厂：每次调用新建一个 SqlSugarClient（底层连接由 MySqlConnector 连接池复用）。
/// SqlSugar 只当查询构造用：不用 CodeFirst、全局过滤器与 AOP 改写；实体属性按 snake_case 映射列名。
/// </summary>
public sealed class DbFactory
{
    private readonly string _connectionString;

    public DbFactory(string connectionString)
    {
        _connectionString = connectionString;
    }

    /// <summary>
    /// 新建一个数据库句柄。不在事务里时每条语句各取池中连接；在事务里由 <see cref="InTransactionAsync{T}"/> 管理。
    /// </summary>
    public ISqlSugarClient Create() => new SqlSugarClient(new ConnectionConfig
    {
        DbType = SqlSugar.DbType.MySql,
        ConnectionString = _connectionString,
        IsAutoCloseConnection = true,
        InitKeyType = InitKeyType.Attribute,
        ConfigureExternalServices = new ConfigureExternalServices
        {
            EntityService = MapColumn,
        },
        MoreSettings = new ConnMoreSettings
        {
            DisableNvarchar = true,
            IsAutoRemoveDataCache = false,
        },
    });

    /// <summary>
    /// 新建一个未打开的主库 ADO 连接（同一连接池），供直接读取元数据（如代码生成读表结构）；由调用方打开与释放。
    /// </summary>
    public MySqlConnection CreateConnection() => new(_connectionString);

    /// <summary>
    /// 在一个事务里执行：任一步抛出都整体回滚。事务句柄作为参数传给内层 Service 与 Repository，不放进环境上下文。
    /// 返回即表示已提交，调用方在这之后执行清缓存、日志、推送等提交后的副作用。
    /// </summary>
    public async Task<T> InTransactionAsync<T>(Func<ISqlSugarClient, Task<T>> work, IsolationLevel isolationLevel = IsolationLevel.Unspecified)
    {
        using var db = Create();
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
            await db.Ado.RollbackTranAsync().ConfigureAwait(false);
            throw;
        }
        await db.Ado.CommitTranAsync().ConfigureAwait(false);
        return result;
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
            throw new FormatException("YUDAO_DATABASE_URL 格式应为 mysql://用户:密码@主机:端口/库名");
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
}
