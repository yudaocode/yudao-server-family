using System.Data.Common;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace Yudao.Framework.Db;

/// <summary>
/// 数据库会话级命名锁：MySQL <c>GET_LOCK(名称, 0)</c>，PostgreSQL <c>pg_try_advisory_lock(hashtextextended(名称, 0))</c>，取不到立即返回。
/// 持有期间占用一条不进连接池的专用连接（<see cref="DbFactory.CreateUnpooledConnection"/>），释放时关闭连接、结束会话；进程退出或连接断开时
/// 数据库同样收回。锁不按时间过期，慢查询、库端排队都不会让持有者在写完之前失去它，用于给 Redis 租约之外的一段「读—判断—写入」兜底互斥。
/// 业务语句仍走连接池：在锁内执行并在释放前返回的写入已经自动提交，下一个持有者读得到。
/// </summary>
public sealed class DbNamedLock : IAsyncDisposable
{
    /// <summary>MySQL 锁名上限 64 个字符，超出时改用名称的 SHA-256 摘要。</summary>
    private const int MySqlMaxNameLength = 64;

    private readonly DbConnection _connection;

    private DbNamedLock(DbConnection connection) => _connection = connection;

    /// <summary>尝试取锁：取到返回持有者（用完释放），已被其它会话持有时返回 null。连接或语句失败照常抛出。</summary>
    public static async Task<DbNamedLock?> TryAcquireAsync(DbFactory factory, string name, CancellationToken cancellationToken = default)
    {
        var connection = factory.CreateUnpooledConnection();
        try
        {
            await connection.OpenAsync(cancellationToken).ConfigureAwait(false);
            var command = connection.CreateCommand();
            await using (command.ConfigureAwait(false))
            {
                var parameter = command.CreateParameter();
                parameter.ParameterName = "@name";
                if (factory.Dialect == DbDialect.PostgreSql)
                {
                    command.CommandText = "SELECT pg_try_advisory_lock(hashtextextended(@name, 0))";
                    parameter.Value = name;
                }
                else
                {
                    command.CommandText = "SELECT GET_LOCK(@name, 0)";
                    parameter.Value = MySqlName(name);
                }
                command.Parameters.Add(parameter);
                var result = await command.ExecuteScalarAsync(cancellationToken).ConfigureAwait(false);
                // GET_LOCK：1 取到、0 被占用、NULL 出错；pg_try_advisory_lock：true / false
                if (result is null or DBNull || !Convert.ToBoolean(result, CultureInfo.InvariantCulture))
                {
                    await connection.DisposeAsync().ConfigureAwait(false);
                    return null;
                }
            }
            return new DbNamedLock(connection);
        }
        catch
        {
            await connection.DisposeAsync().ConfigureAwait(false);
            throw;
        }
    }

    /// <summary>MySQL 实际使用的锁名：不超过 64 个字符时原样使用，否则为 <c>sha256:</c> 加摘要的前 57 位十六进制（共 64 个字符）。</summary>
    internal static string MySqlName(string name) =>
        name.Length <= MySqlMaxNameLength
            ? name
            : "sha256:" + Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(name)))[..(MySqlMaxNameLength - "sha256:".Length)];

    /// <summary>关闭专用连接、结束会话，锁由数据库随会话收回。</summary>
    public ValueTask DisposeAsync() => _connection.DisposeAsync();
}
