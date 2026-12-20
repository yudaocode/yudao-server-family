namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>TextDetector</c> 与 <c>TextStatistics</c>：没有任何 magic 命中时的兜底，只看开头 N 个字节，
/// 统计各字节出现次数，判断像不像 ASCII 或 UTF-8 文本。
/// </summary>
internal static class TextDetector
{
    /// <summary>像文本返回 true（text/plain），否则 false（application/octet-stream）。</summary>
    public static bool IsText(ReadOnlySpan<byte> data, int bytesToTest)
    {
        if (data.Length > bytesToTest)
        {
            data = data[..bytesToTest];
        }
        Span<int> counts = stackalloc int[256];
        foreach (var b in data)
        {
            counts[b]++;
        }
        var total = data.Length;
        return IsMostlyAscii(counts, total) || LooksLikeUtf8(counts);
    }

    private static int Count(ReadOnlySpan<int> counts, int from, int to)
    {
        var n = 0;
        for (var i = from; i < to; i++)
        {
            n += counts[i];
        }
        return n;
    }

    /// <summary>允许出现在文本里的控制字符：制表、换行、回车、换页、ESC。</summary>
    private static int CountSafeControl(ReadOnlySpan<int> counts)
    {
        return counts['\t'] + counts['\n'] + counts['\r'] + counts[0x0C] + counts[0x1B];
    }

    /// <summary>对应 isMostlyAscii：不安全的控制字符少于 2%，可打印 ASCII 加安全控制字符超过 90%。</summary>
    private static bool IsMostlyAscii(ReadOnlySpan<int> counts, int total)
    {
        var control = Count(counts, 0, 0x20);
        var ascii = Count(counts, 0x20, 128);
        var safe = CountSafeControl(counts);
        return total > 0 && (control - safe) * 100 < total * 2 && (ascii + safe) * 100 > total * 90;
    }

    /// <summary>对应 looksLikeUTF8：UTF-8 起始字节与续字节数量大致对应，且没有 0xF8 以上的字节。</summary>
    private static bool LooksLikeUtf8(ReadOnlySpan<int> counts)
    {
        var control = Count(counts, 0, 0x20);
        var utf8 = Count(counts, 0x20, 0x80);
        var safe = CountSafeControl(counts);
        var expectedContinuation = 0;
        var leading0 = Count(counts, 0xC0, 0xE0);
        var leading1 = Count(counts, 0xE0, 0xF0);
        var leading2 = Count(counts, 0xF0, 0xF8);
        utf8 += leading0 + leading1 + leading2;
        expectedContinuation += leading0 + (2 * leading1) + (3 * leading2);
        var continuation = Count(counts, 0x80, 0xC0);
        return utf8 > 0 && continuation <= expectedContinuation && continuation >= expectedContinuation - 3 &&
            Count(counts, 0xF8, 0x100) == 0 && (control - safe) * 100 < utf8 * 2;
    }
}
