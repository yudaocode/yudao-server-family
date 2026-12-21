using System.Buffers;
using System.Buffers.Binary;
using System.IO.Compression;
using System.Text;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导入的 xlsx 的 zip 预检与受限解压（设计文档 §5.2）：
/// <list type="bullet">
/// <item>打开前自己读结尾记录与中央目录：条目数不超过 <see cref="ZipLimits.MaxEntries"/>、中央目录大小有上限，拒绝 zip64、多卷、加密条目、
/// 压缩方法不是 stored 与 deflate 的条目、重名条目。<c>new ZipArchive</c> 会一次读完整个中央目录，所以要在构造之前判断。</item>
/// <item>读取时不信任声明的大小，按实际解压字节计数：总量不超过 <see cref="ZipLimits.MaxUnzippedBytes"/>，单个条目超过宽限后压缩比不超过
/// <see cref="ZipLimits.MaxInflateRatio"/>，越界立即中止。</item>
/// </list>
/// 只保留 <c>.xml</c> 与 <c>.rels</c> 条目的内容，其它条目只计数。
/// </summary>
internal static class ZipGuard
{
    private const int EndRecordSize = 22;
    private const int MaxCommentLength = 65535;
    private const int CentralHeaderSize = 46;
    private const uint CentralHeaderSignature = 0x02014b50;
    private const int ReadBufferSize = 81920;

    /// <summary>
    /// 预检并读出所有 XML 条目（条目名 → 内容）。
    /// </summary>
    /// <exception cref="ExcelException">不是合法的 zip，或者越过任一限额。</exception>
    public static Dictionary<string, byte[]> ReadXmlParts(Stream stream, ZipLimits limits)
    {
        Preflight(stream, limits);
        stream.Position = 0;
        try
        {
            using var archive = new ZipArchive(stream, ZipArchiveMode.Read, leaveOpen: true);
            return ReadEntries(archive, limits);
        }
        catch (InvalidDataException exception)
        {
            throw new ExcelException("Excel 文件不是合法的 xlsx: " + exception.Message, exception);
        }
    }

    /// <summary>
    /// 在构造 <see cref="ZipArchive"/> 之前读结尾记录与中央目录并检查。
    /// </summary>
    internal static void Preflight(Stream stream, ZipLimits limits)
    {
        var length = stream.Length;
        if (length < EndRecordSize)
        {
            throw NotZip();
        }
        var tailLength = (int)Math.Min(length, EndRecordSize + MaxCommentLength);
        var tail = new byte[tailLength];
        stream.Position = length - tailLength;
        stream.ReadExactly(tail);

        // 与 ZipArchive 一样取最靠后的结尾记录签名；注释长度必须正好到文件末尾，否则可以在注释里藏一个假的结尾记录
        var end = -1;
        for (var i = tailLength - EndRecordSize; i >= 0; i--)
        {
            if (tail[i] == 0x50 && tail[i + 1] == 0x4B && tail[i + 2] == 0x05 && tail[i + 3] == 0x06)
            {
                end = i;
                break;
            }
        }
        if (end < 0)
        {
            throw NotZip();
        }
        var record = tail.AsSpan(end);
        var commentLength = BinaryPrimitives.ReadUInt16LittleEndian(record[20..]);
        if (EndRecordSize + commentLength != record.Length)
        {
            throw new ExcelException("Excel 文件不是合法的 xlsx: zip 结尾记录的注释长度不一致");
        }
        if (end >= 20 && tail[end - 20] == 0x50 && tail[end - 19] == 0x4B && tail[end - 18] == 0x06 && tail[end - 17] == 0x07)
        {
            throw new ExcelException("Excel 文件使用了 zip64，不支持");
        }
        var diskNumber = BinaryPrimitives.ReadUInt16LittleEndian(record[4..]);
        var centralDisk = BinaryPrimitives.ReadUInt16LittleEndian(record[6..]);
        var entriesOnDisk = BinaryPrimitives.ReadUInt16LittleEndian(record[8..]);
        var entries = BinaryPrimitives.ReadUInt16LittleEndian(record[10..]);
        var centralSize = BinaryPrimitives.ReadUInt32LittleEndian(record[12..]);
        var centralOffset = BinaryPrimitives.ReadUInt32LittleEndian(record[16..]);
        if (entries == ushort.MaxValue || entriesOnDisk == ushort.MaxValue || centralSize == uint.MaxValue || centralOffset == uint.MaxValue)
        {
            throw new ExcelException("Excel 文件使用了 zip64，不支持");
        }
        if (diskNumber != 0 || centralDisk != 0 || entries != entriesOnDisk)
        {
            throw new ExcelException("Excel 文件是多卷 zip，不支持");
        }
        if (entries > limits.MaxEntries)
        {
            throw new ExcelException($"Excel 文件的条目数 {entries} 超过 {limits.MaxEntries}");
        }
        if (centralSize > limits.MaxCentralDirectoryBytes)
        {
            throw new ExcelException($"Excel 文件的中央目录 {centralSize} 字节，超过 {limits.MaxCentralDirectoryBytes}");
        }
        var endOffset = length - tailLength + end;
        if (centralOffset + (long)centralSize > endOffset)
        {
            throw new ExcelException("Excel 文件不是合法的 xlsx: 中央目录越界");
        }

        var central = new byte[centralSize];
        stream.Position = centralOffset;
        stream.ReadExactly(central);
        CheckCentralDirectory(central, entries);
    }

    private static void CheckCentralDirectory(byte[] central, int entries)
    {
        var names = new HashSet<string>(StringComparer.Ordinal);
        var position = 0;
        for (var i = 0; i < entries; i++)
        {
            var header = central.AsSpan(position);
            if (header.Length < CentralHeaderSize || BinaryPrimitives.ReadUInt32LittleEndian(header) != CentralHeaderSignature)
            {
                throw new ExcelException("Excel 文件不是合法的 xlsx: 中央目录损坏");
            }
            var flags = BinaryPrimitives.ReadUInt16LittleEndian(header[8..]);
            var method = BinaryPrimitives.ReadUInt16LittleEndian(header[10..]);
            var compressedSize = BinaryPrimitives.ReadUInt32LittleEndian(header[20..]);
            var uncompressedSize = BinaryPrimitives.ReadUInt32LittleEndian(header[24..]);
            int nameLength = BinaryPrimitives.ReadUInt16LittleEndian(header[28..]);
            int extraLength = BinaryPrimitives.ReadUInt16LittleEndian(header[30..]);
            int commentLength = BinaryPrimitives.ReadUInt16LittleEndian(header[32..]);
            var localOffset = BinaryPrimitives.ReadUInt32LittleEndian(header[42..]);
            var total = CentralHeaderSize + nameLength + extraLength + commentLength;
            if (header.Length < total)
            {
                throw new ExcelException("Excel 文件不是合法的 xlsx: 中央目录损坏");
            }
            var name = Encoding.UTF8.GetString(header.Slice(CentralHeaderSize, nameLength));
            // 第 0 位：加密；第 6 位：强加密；第 13 位：中央目录加密
            if ((flags & 0x2041) != 0)
            {
                throw new ExcelException($"Excel 文件条目 {name} 已加密，不支持");
            }
            if (method is not (0 or 8))
            {
                throw new ExcelException($"Excel 文件条目 {name} 的压缩方法 {method} 不支持");
            }
            if (compressedSize == uint.MaxValue || uncompressedSize == uint.MaxValue || localOffset == uint.MaxValue
                || HasZip64Extra(header.Slice(CentralHeaderSize + nameLength, extraLength)))
            {
                throw new ExcelException("Excel 文件使用了 zip64，不支持");
            }
            if (!names.Add(name))
            {
                throw new ExcelException($"Excel 文件有重名的条目 {name}");
            }
            position += total;
        }
    }

    private static bool HasZip64Extra(ReadOnlySpan<byte> extra)
    {
        var position = 0;
        while (extra.Length - position >= 4)
        {
            var id = BinaryPrimitives.ReadUInt16LittleEndian(extra[position..]);
            int size = BinaryPrimitives.ReadUInt16LittleEndian(extra[(position + 2)..]);
            if (id == 0x0001)
            {
                return true;
            }
            position += 4 + size;
        }
        return false;
    }

    private static Dictionary<string, byte[]> ReadEntries(ZipArchive archive, ZipLimits limits)
    {
        var parts = new Dictionary<string, byte[]>(StringComparer.Ordinal);
        long total = 0;
        var buffer = ArrayPool<byte>.Shared.Rent(ReadBufferSize);
        try
        {
            foreach (var entry in archive.Entries)
            {
                var name = entry.FullName;
                if (name.EndsWith('/'))
                {
                    continue;
                }
                var keep = name.EndsWith(".xml", StringComparison.Ordinal) || name.EndsWith(".rels", StringComparison.Ordinal);
                using var content = keep ? new MemoryStream() : null;
                long read = 0;
                using (var source = entry.Open())
                {
                    int count;
                    while ((count = source.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        read += count;
                        total += count;
                        if (total > limits.MaxUnzippedBytes)
                        {
                            throw new ExcelException($"Excel 文件解压后超过 {limits.MaxUnzippedBytes} 字节");
                        }
                        if (read > limits.GraceEntryBytes && read > entry.CompressedLength * limits.MaxInflateRatio)
                        {
                            throw new ExcelException($"Excel 文件条目 {name} 的压缩比超过 {limits.MaxInflateRatio} 倍");
                        }
                        content?.Write(buffer, 0, count);
                    }
                }
                if (content is not null)
                {
                    parts[name] = content.ToArray();
                }
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
        return parts;
    }

    private static ExcelException NotZip() => new("Excel 文件不是合法的 xlsx: 找不到 zip 结尾记录");
}
