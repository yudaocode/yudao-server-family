using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.UnitTests.Db;

/// <summary>
/// 只够 MySqlConnector 登录并执行文本查询的假 MySQL 服务端，用来核对驱动实际下发的语句。GET_LOCK 总是返回 1（OceanBase 首次并发申请同一名称时会
/// 这样）；INSERT 的第一个值当主键，被另一个未结束的事务占用时等它结束；其它语句直接应答成功。
/// </summary>
internal sealed partial class FakeMySqlServer : IAsyncDisposable
{
    private const uint Capabilities = 0x1 | 0x2 | 0x4 | 0x8 | 0x200 | 0x2000 | 0x8000 | 0x10000 | 0x20000 | 0x80000;

    private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource _stop = new();
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _rows = new(StringComparer.Ordinal);
    private readonly string _version;

    public FakeMySqlServer(string version)
    {
        _version = version;
        _listener.Start();
        _ = AcceptAsync();
    }

    /// <summary>INSERT 直接报这个错误号，0 为不报错。</summary>
    public ushort InsertError { get; init; }

    /// <summary>按到达顺序收到的语句。</summary>
    public ConcurrentQueue<string> Statements { get; } = new();

    public string Url => "mysql://u:p@127.0.0.1:" + ((IPEndPoint)_listener.LocalEndpoint).Port.ToString(CultureInfo.InvariantCulture) + "/db";

    public async ValueTask DisposeAsync()
    {
        await _stop.CancelAsync();
        _listener.Stop();
        _stop.Dispose();
    }

    [GeneratedRegex(@"VALUES \((-?\d+)", RegexOptions.CultureInvariant)]
    private static partial Regex InsertedId();

    private async Task AcceptAsync()
    {
        var stop = _stop.Token;
        try
        {
            while (true)
            {
                _ = ServeAsync(await _listener.AcceptTcpClientAsync(stop), stop);
            }
        }
        catch (Exception exception) when (exception is OperationCanceledException or SocketException or ObjectDisposedException)
        {
            // 测试结束
        }
    }

    private async Task ServeAsync(TcpClient client, CancellationToken stop)
    {
        var held = new List<SemaphoreSlim>();
        try
        {
            using (client)
            {
                var stream = client.GetStream();
                await SendAsync(stream, 0, Handshake(), stop);
                await ReadPacketAsync(stream, stop);
                await SendAsync(stream, 2, Ok, stop);
                while (await ReadPacketAsync(stream, stop) is { } packet && packet[0] != 0x01)
                {
                    if (packet[0] == 0x03)
                    {
                        await QueryAsync(stream, Encoding.UTF8.GetString(packet, 1, packet.Length - 1), held, stop);
                    }
                    else
                    {
                        await SendAsync(stream, 1, Ok, stop);
                    }
                }
            }
        }
        catch (Exception exception) when (exception is OperationCanceledException or IOException or ObjectDisposedException)
        {
            // 客户端断开或测试结束
        }
        finally
        {
            ReleaseRows(held);
        }
    }

    private async Task QueryAsync(NetworkStream stream, string sql, List<SemaphoreSlim> held, CancellationToken stop)
    {
        Statements.Enqueue(sql);
        if (sql.StartsWith("INSERT", StringComparison.OrdinalIgnoreCase))
        {
            if (InsertError != 0)
            {
                await SendAsync(stream, 1, [0xff, (byte)InsertError, (byte)(InsertError >> 8), .. "#HY000synthetic"u8], stop);
                return;
            }
            var row = _rows.GetOrAdd(InsertedId().Match(sql).Groups[1].Value, _ => new SemaphoreSlim(1, 1));
            await row.WaitAsync(stop);
            held.Add(row);
        }
        else if (sql.StartsWith("COMMIT", StringComparison.OrdinalIgnoreCase) || sql.StartsWith("ROLLBACK", StringComparison.OrdinalIgnoreCase))
        {
            ReleaseRows(held);
        }
        else if (sql.StartsWith("SELECT", StringComparison.OrdinalIgnoreCase))
        {
            var version = sql.Contains("VERSION()", StringComparison.OrdinalIgnoreCase);
            var value = Encoding.UTF8.GetBytes(version ? _version : "1");
            // 列类型：253 VAR_STRING、8 BIGINT
            byte[] column = [3, .. "def"u8, 0, 0, 0, 1, (byte)'v', 0, 12, 45, 0, 255, 0, 0, 0, version ? (byte)253 : (byte)8, 0, 0, 0, 0, 0];
            byte[] eof = [0xfe, 0, 0, 2, 0];
            byte sequence = 1;
            foreach (var payload in new byte[][] { [1], column, eof, [(byte)value.Length, .. value], eof })
            {
                await SendAsync(stream, sequence++, payload, stop);
            }
            return;
        }
        await SendAsync(stream, 1, Ok, stop);
    }

    private static void ReleaseRows(List<SemaphoreSlim> held)
    {
        held.ForEach(row => row.Release());
        held.Clear();
    }

    private static byte[] Ok => [0, 0, 0, 2, 0, 0, 0];

    private static byte[] Handshake()
    {
        var salt = Enumerable.Repeat((byte)'a', 20).ToArray();
        return
        [
            10, .. "5.7.25\0"u8, 1, 0, 0, 0, .. salt[..8], 0, unchecked((byte)Capabilities), unchecked((byte)(Capabilities >> 8)), 45, 2, 0,
            (byte)(Capabilities >> 16), (byte)(Capabilities >> 24), 21, .. new byte[10], .. salt[8..], 0, .. "mysql_native_password\0"u8,
        ];
    }

    private static async Task SendAsync(NetworkStream stream, byte sequence, byte[] payload, CancellationToken stop) =>
        await stream.WriteAsync((byte[])[(byte)payload.Length, (byte)(payload.Length >> 8), 0, sequence, .. payload], stop);

    private static async Task<byte[]?> ReadPacketAsync(NetworkStream stream, CancellationToken stop)
    {
        var header = new byte[4];
        if (await stream.ReadAtLeastAsync(header, 4, throwOnEndOfStream: false, stop) < 4)
        {
            return null;
        }
        header[3] = 0;
        var payload = new byte[BinaryPrimitives.ReadInt32LittleEndian(header)];
        await stream.ReadExactlyAsync(payload, stop);
        return payload;
    }
}
