using System.Buffers.Binary;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using Xunit;
using Yudao.Framework.Excel;

namespace Yudao.UnitTests.Excel;

/// <summary>
/// zip 防护的各条拒绝路径：条目数、实际解压总量、压缩比（含 100 KiB 宽限）、zip64、加密、压缩方法、重名、结尾记录与中央目录损坏、截断、非 zip。
/// 限额用 <see cref="ZipLimits"/> 缩小，避免在单测里构造 256 MiB 的数据。
/// </summary>
public class ZipGuardTests
{
    private static MemoryStream Open(byte[] content) => new(content, writable: false);

    private static Dictionary<string, byte[]> ReadParts(byte[] content, ZipLimits? limits = null)
    {
        using var stream = Open(content);
        return ZipGuard.ReadXmlParts(stream, limits ?? ZipLimits.Default);
    }

    private static byte[] SingleEntry(string name, byte[] data, CompressionLevel level = CompressionLevel.Optimal) =>
        XlsxBuilder.Zip([(name, data)], level);

    private static byte[] Entries(int count)
    {
        var parts = Enumerable.Range(0, count).Select(i => ($"p{i}.xml", Encoding.UTF8.GetBytes("<a/>")));
        return XlsxBuilder.Zip(parts);
    }

    /// <summary>中央目录起点（结尾记录里的偏移）。</summary>
    private static int CentralOffset(byte[] zip) => (int)BinaryPrimitives.ReadUInt32LittleEndian(zip.AsSpan(zip.Length - 22 + 16));

    [Fact]
    public void ReadsXmlPartsAndSkipsOthers()
    {
        var content = XlsxBuilder.Zip([("a.xml", Encoding.UTF8.GetBytes("<a/>")), ("b.rels", Encoding.UTF8.GetBytes("<r/>")), ("c.bin", [1, 2, 3]), ("dir/", [])]);
        var parts = ReadParts(content);
        string[] expected = ["a.xml", "b.rels"];
        Assert.Equal(expected, parts.Keys.Order(StringComparer.Ordinal).ToArray());
        Assert.Equal("<a/>", Encoding.UTF8.GetString(parts["a.xml"]));
    }

    [Fact]
    public void EntryCountAtTheLimitPassesAndOneMoreIsRejectedBeforeZipArchiveIsBuilt()
    {
        Assert.Equal(1000, ReadParts(Entries(1000)).Count);
        var exception = Assert.Throws<ExcelException>(() => ReadParts(Entries(1001)));
        Assert.Contains("条目数", exception.Message, StringComparison.Ordinal);
        Assert.Throws<ExcelException>(() => ReadParts(Entries(3), new ZipLimits { MaxEntries = 2 }));
    }

    [Fact]
    public void ActualUnzippedTotalIsLimited()
    {
        var data = RandomNumberGenerator.GetBytes(20_000);
        var content = SingleEntry("big.bin", data);
        var limits = new ZipLimits { MaxUnzippedBytes = 10_000 };
        var exception = Assert.Throws<ExcelException>(() => ReadParts(content, limits));
        Assert.Contains("解压后超过", exception.Message, StringComparison.Ordinal);
        // 总量是各条目之和：两个 6000 字节的条目超过 10000
        var two = XlsxBuilder.Zip([("a.bin", RandomNumberGenerator.GetBytes(6000)), ("b.bin", RandomNumberGenerator.GetBytes(6000))]);
        Assert.Throws<ExcelException>(() => ReadParts(two, limits));
        Assert.Empty(ReadParts(SingleEntry("ok.bin", RandomNumberGenerator.GetBytes(10_000)), limits));
    }

    [Fact]
    public void InflateRatioIsCheckedOnlyAfterTheGraceBytes()
    {
        // 2 MiB 的零压缩后只有 2 KiB 左右，超过宽限后压缩比远大于 100
        var bomb = SingleEntry("xl/media/big.bin", new byte[2 << 20]);
        var exception = Assert.Throws<ExcelException>(() => ReadParts(bomb));
        Assert.Contains("压缩比", exception.Message, StringComparison.Ordinal);
        // 同样的压缩比但没超过宽限（100 KiB）：放行
        Assert.Empty(ReadParts(SingleEntry("small.bin", new byte[50 << 10])));
        // 宽限与比值可调：比值 1 时 50 KiB 的零也超限
        Assert.Throws<ExcelException>(() => ReadParts(
            SingleEntry("small.bin", new byte[50 << 10]), new ZipLimits { GraceEntryBytes = 1024, MaxInflateRatio = 1 }));
        // 不可压缩的数据压缩比约为 1
        Assert.Empty(ReadParts(SingleEntry("random.bin", RandomNumberGenerator.GetBytes(200 << 10))));
    }

    [Fact]
    public void XmlBombInsideAnXmlEntryIsRejectedToo()
    {
        var xml = new StringBuilder("<a>").Append('x', 3 << 20).Append("</a>").ToString();
        Assert.Throws<ExcelException>(() => ReadParts(SingleEntry("xl/worksheets/sheet1.xml", Encoding.UTF8.GetBytes(xml))));
    }

    [Fact]
    public void Zip64EndRecordsAreRejected()
    {
        // 条目数 0xFFFF
        var end = new byte[22];
        end[0] = 0x50;
        end[1] = 0x4B;
        end[2] = 0x05;
        end[3] = 0x06;
        BinaryPrimitives.WriteUInt16LittleEndian(end.AsSpan(8), 0xFFFF);
        BinaryPrimitives.WriteUInt16LittleEndian(end.AsSpan(10), 0xFFFF);
        var exception = Assert.Throws<ExcelException>(() => ReadParts(end));
        Assert.Contains("zip64", exception.Message, StringComparison.Ordinal);

        // 中央目录偏移 0xFFFFFFFF
        var offset = (byte[])end.Clone();
        BinaryPrimitives.WriteUInt16LittleEndian(offset.AsSpan(8), 1);
        BinaryPrimitives.WriteUInt16LittleEndian(offset.AsSpan(10), 1);
        BinaryPrimitives.WriteUInt32LittleEndian(offset.AsSpan(16), uint.MaxValue);
        Assert.Throws<ExcelException>(() => ReadParts(offset));

        // zip64 结尾记录定位器（签名 PK\x06\x07）紧挨在结尾记录之前
        var locator = new byte[20 + 22];
        locator[0] = 0x50;
        locator[1] = 0x4B;
        locator[2] = 0x06;
        locator[3] = 0x07;
        end.CopyTo(locator, 20);
        BinaryPrimitives.WriteUInt16LittleEndian(locator.AsSpan(20 + 8), 0);
        BinaryPrimitives.WriteUInt16LittleEndian(locator.AsSpan(20 + 10), 0);
        Assert.Throws<ExcelException>(() => ReadParts(locator));
    }

    [Fact]
    public void CentralDirectoryFlagsAreChecked()
    {
        var content = SingleEntry("a.xml", Encoding.UTF8.GetBytes("<a/>"));
        var central = CentralOffset(content);

        var encrypted = (byte[])content.Clone();
        encrypted[central + 8] |= 0x01;
        var exception = Assert.Throws<ExcelException>(() => ReadParts(encrypted));
        Assert.Contains("加密", exception.Message, StringComparison.Ordinal);

        var strong = (byte[])content.Clone();
        strong[central + 8] |= 0x40;
        Assert.Throws<ExcelException>(() => ReadParts(strong));

        var method = (byte[])content.Clone();
        BinaryPrimitives.WriteUInt16LittleEndian(method.AsSpan(central + 10), 12);
        exception = Assert.Throws<ExcelException>(() => ReadParts(method));
        Assert.Contains("压缩方法", exception.Message, StringComparison.Ordinal);

        var size64 = (byte[])content.Clone();
        BinaryPrimitives.WriteUInt32LittleEndian(size64.AsSpan(central + 24), uint.MaxValue);
        Assert.Throws<ExcelException>(() => ReadParts(size64));

        var signature = (byte[])content.Clone();
        signature[central] = 0;
        Assert.Throws<ExcelException>(() => ReadParts(signature));
    }

    [Fact]
    public void DuplicateEntryNamesAreRejected()
    {
        var content = XlsxBuilder.Zip([("a.xml", Encoding.UTF8.GetBytes("<a/>")), ("b.xml", Encoding.UTF8.GetBytes("<a/>"))]);
        // 把第二个条目的中央目录文件名 b.xml 改成 a.xml（长度相同）
        var central = CentralOffset(content);
        var second = content.AsSpan(central + 46 + 5);
        var offset = second.IndexOf("b.xml"u8);
        Assert.True(offset >= 0);
        "a.xml"u8.CopyTo(content.AsSpan(central + 46 + 5 + offset));
        var exception = Assert.Throws<ExcelException>(() => ReadParts(content));
        Assert.Contains("重名", exception.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void CommentLengthMustReachTheEndOfTheFile()
    {
        // 结尾记录之后多出的字节（注释长度是 0）：和 ZipArchive 一样取最靠后的签名，长度对不上就拒绝
        var content = SingleEntry("a.xml", Encoding.UTF8.GetBytes("<a/>"));
        var trailing = content.Concat(new byte[5]).ToArray();
        var exception = Assert.Throws<ExcelException>(() => ReadParts(trailing));
        Assert.Contains("注释长度", exception.Message, StringComparison.Ordinal);
        // 注释长度正好到文件末尾时放行
        var withComment = content.Concat(new byte[5]).ToArray();
        BinaryPrimitives.WriteUInt16LittleEndian(withComment.AsSpan(content.Length - 2), 5);
        Assert.Single(ReadParts(withComment));
    }

    [Fact]
    public void TruncatedAndNonZipInputsAreRejected()
    {
        var content = SingleEntry("a.xml", Encoding.UTF8.GetBytes("<a/>"));
        Assert.Throws<ExcelException>(() => ReadParts(content[..^10]));
        Assert.Throws<ExcelException>(() => ReadParts(RandomNumberGenerator.GetBytes(100)));
        Assert.Throws<ExcelException>(() => ReadParts(Encoding.UTF8.GetBytes("PK")));
        // 中央目录偏移越界
        var outside = (byte[])content.Clone();
        BinaryPrimitives.WriteUInt32LittleEndian(outside.AsSpan(outside.Length - 22 + 16), (uint)content.Length);
        Assert.Throws<ExcelException>(() => ReadParts(outside));
        // 中央目录大小超过上限
        Assert.Throws<ExcelException>(() => ReadParts(content, new ZipLimits { MaxCentralDirectoryBytes = 10 }));
    }

    [Fact]
    public void CorruptCompressedDataIsAnExcelException()
    {
        var content = SingleEntry("a.xml", Encoding.UTF8.GetBytes(new string('a', 5000)));
        // 破坏第一个条目的压缩数据（本地文件头 30 字节 + 文件名 5 字节之后）
        var broken = (byte[])content.Clone();
        for (var i = 35; i < 45; i++)
        {
            broken[i] = 0xFF;
        }
        Assert.Throws<ExcelException>(() => ReadParts(broken));
    }
}
