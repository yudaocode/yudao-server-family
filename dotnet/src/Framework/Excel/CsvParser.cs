using System.Text;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Excel;

/// <summary>
/// commons-csv 1.14.1 的 <c>CSVFormat.DEFAULT</c>（Fesod 读 CSV 的默认格式），规则同 Rust <c>csv.rs</c>、Go <c>csv.go</c>：
/// <list type="bullet">
/// <item>逗号分隔，CR、LF、CRLF 都是换行，空行不算记录。</item>
/// <item>字段以双引号开头时到配对的双引号结束，<c>""</c> 表示一个双引号，其间可以有逗号和换行；其它位置的双引号是普通字符。</item>
/// <item>结束的双引号之后只能是空白（丢弃），否则报 <see cref="ExcelException"/>。</item>
/// <item>双引号到结尾都没有配对时丢弃这条记录、正常结束（Fesod <c>CsvExcelReadExecutor#isBenignCsvParseException</c>）。</item>
/// </list>
/// </summary>
internal static class CsvParser
{
    /// <summary>逐条读取记录，字段是没有去空白的原文。</summary>
    public static IEnumerable<List<string>> Read(string text)
    {
        var position = 0;
        while (true)
        {
            while (position < text.Length && text[position] is '\r' or '\n')
            {
                position++;
            }
            if (position == text.Length)
            {
                yield break;
            }
            var record = new List<string>();
            while (true)
            {
                var value = position < text.Length && text[position] == '"' ? ReadQuoted(text, ref position) : ReadPlain(text, ref position);
                if (value is null)
                {
                    yield break;
                }
                record.Add(value);
                if (position == text.Length || text[position] != ',')
                {
                    break;
                }
                position++;
            }
            yield return record;
        }
    }

    private static string ReadPlain(string text, ref int position)
    {
        var start = position;
        var length = text.AsSpan(start).IndexOfAny(',', '\r', '\n');
        position = length < 0 ? text.Length : start + length;
        return text[start..position];
    }

    /// <summary>从开头的双引号读到字段结束（逗号、换行或结尾）；双引号没有配对时返回 null。</summary>
    private static string? ReadQuoted(string text, ref int position)
    {
        var value = new StringBuilder();
        position++;
        while (true)
        {
            var length = text.AsSpan(position).IndexOf('"');
            if (length < 0)
            {
                return null;
            }
            value.Append(text, position, length);
            position += length + 1;
            if (position == text.Length || text[position] != '"')
            {
                break;
            }
            value.Append('"');
            position++;
        }
        for (; position < text.Length && text[position] is not (',' or '\r' or '\n'); position++)
        {
            if (!StringUtils.IsJavaWhitespace(text[position]))
            {
                throw new ExcelException($"CSV 第 {position + 1} 个字符：结束的双引号之后有多余字符");
            }
        }
        return value.ToString();
    }
}
