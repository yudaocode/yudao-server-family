using System.Globalization;
using System.Text;

namespace Yudao.Framework.Excel;

/// <summary>OOXML 的 <c>_xHHHH_</c> 转义（POI <c>XSSFRichTextString#utfDecode</c>）。</summary>
internal static class XlsxEscapes
{
    /// <summary><paramref name="value"/> 的第 <paramref name="index"/> 个字符起是否是 <c>_xHHHH_</c>。</summary>
    public static bool IsEscapeAt(string value, int index)
    {
        if (value.Length - index < 7 || value[index] != '_' || value[index + 1] != 'x' || value[index + 6] != '_')
        {
            return false;
        }
        for (var i = index + 2; i < index + 6; i++)
        {
            if (!char.IsAsciiHexDigit(value[i]))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>还原 <c>_xHHHH_</c> 转义（一个转义是一个 UTF-16 码元，两个代理项的转义相邻时还原成一个字符）。</summary>
    public static string Decode(string value)
    {
        if (!value.Contains("_x", StringComparison.Ordinal))
        {
            return value;
        }
        var text = new StringBuilder(value.Length);
        var i = 0;
        while (i < value.Length)
        {
            if (value[i] == '_' && IsEscapeAt(value, i))
            {
                text.Append((char)int.Parse(value.AsSpan(i + 2, 4), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture));
                i += 7;
            }
            else
            {
                text.Append(value[i]);
                i++;
            }
        }
        return text.ToString();
    }
}
