using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace Yudao.Framework.Captcha;

/// <summary>
/// 坐标点，对应 AJ PointVO。
/// </summary>
internal readonly record struct CaptchaPoint(string SecretKey, int X, int Y)
{
    /// <summary>
    /// 对应 PointVO#toJsonString：{"secretKey":"%s","x":%d,"y":%d}。
    /// </summary>
    public string ToJson() =>
        string.Create(CultureInfo.InvariantCulture, $$"""{"secretKey":"{{SecretKey}}","x":{{X}},"y":{{Y}}}""");
}

/// <summary>
/// 解析结果可能失败的坐标点（Java 里解析失败得到 null）。
/// </summary>
internal readonly record struct CaptchaOptionalPoint(CaptchaPoint Point, bool Ok);

/// <summary>
/// 加解密失败，文案与 Java（AJ AESUtil）一致，会作为 repMsg 返回。
/// </summary>
internal sealed class CaptchaCryptoException : Exception
{
    public CaptchaCryptoException(string message) : base(message)
    {
    }
}

/// <summary>
/// 随机数、AES/ECB 加解密与坐标解析，行为对应 AJ AESUtil、PointVO、JsonUtil。
/// </summary>
internal static class CaptchaCodec
{
    private const string KeyChars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
    private const string FinalBlockMessage =
        "Given final block not properly padded. Such issues can arise if a bad key is used during decryption.";

    /// <summary>
    /// 返回 [0, n) 的随机整数；n 不为正时返回 0。
    /// </summary>
    public static int RandomInt(int n) => n <= 0 ? 0 : RandomNumberGenerator.GetInt32(n);

    /// <summary>
    /// 返回 [min, max) 的随机整数；max 不大于 min 时返回 min。
    /// </summary>
    public static int RandomRange(int min, int max) => max <= min ? min : min + RandomInt(max - min);

    /// <summary>
    /// 对应 AJ AESUtil.getKey()：16 个字母数字字符。
    /// </summary>
    public static string GenerateKey()
    {
        return string.Create(16, 0, static (span, _) =>
        {
            for (int i = 0; i < span.Length; i++)
            {
                span[i] = KeyChars[RandomInt(KeyChars.Length)];
            }
        });
    }

    /// <summary>
    /// AES/ECB/PKCS5Padding 后标准 Base64；key 为空白时原样返回（AJ AESUtil.aesEncrypt）。
    /// </summary>
    public static string Encrypt(string plain, string key)
    {
        if (string.IsNullOrWhiteSpace(key))
        {
            return plain;
        }
        using Aes aes = CreateAes(key);
        byte[] encrypted = aes.EncryptEcb(Encoding.UTF8.GetBytes(plain), PaddingMode.PKCS7);
        return Convert.ToBase64String(encrypted);
    }

    /// <summary>
    /// 解密；key 为空白时原样返回。密文为空时返回 false（Java 返回 null）。
    /// </summary>
    public static bool TryDecrypt(string encrypted, string key, out string plain)
    {
        plain = string.Empty;
        if (string.IsNullOrWhiteSpace(key))
        {
            plain = encrypted;
            return true;
        }
        if (encrypted.Length == 0)
        {
            return false;
        }
        using Aes aes = CreateAes(key);
        byte[] data = DecodeBase64(encrypted);
        if (data.Length == 0 || data.Length % 16 != 0)
        {
            throw new CaptchaCryptoException("Input length must be multiple of 16 when decrypting with padded cipher");
        }
        byte[] decrypted = aes.DecryptEcb(data, PaddingMode.None);
        int pad = decrypted[^1];
        if (pad == 0 || pad > 16)
        {
            throw new CaptchaCryptoException(FinalBlockMessage);
        }
        for (int i = decrypted.Length - pad; i < decrypted.Length; i++)
        {
            if (decrypted[i] != pad)
            {
                throw new CaptchaCryptoException(FinalBlockMessage);
            }
        }
        plain = ToValidUtf8(decrypted.AsSpan(0, decrypted.Length - pad));
        return true;
    }

    private static Aes CreateAes(string key)
    {
        byte[] keyBytes = Encoding.UTF8.GetBytes(key);
        if (keyBytes.Length is not (16 or 24 or 32))
        {
            throw new CaptchaCryptoException(
                string.Create(CultureInfo.InvariantCulture, $"Invalid AES key length: {keyBytes.Length} bytes"));
        }
        Aes aes = Aes.Create();
        aes.Key = keyBytes;
        return aes;
    }

    /// <summary>
    /// 标准 Base64（要求补齐，忽略换行），非法时的文案取 Go 版本的格式。
    /// </summary>
    private static byte[] DecodeBase64(string encrypted)
    {
        var filtered = new StringBuilder(encrypted.Length);
        for (int i = 0; i < encrypted.Length; i++)
        {
            char c = encrypted[i];
            if (c is '\r' or '\n')
            {
                continue;
            }
            bool valid = c is (>= 'A' and <= 'Z') or (>= 'a' and <= 'z') or (>= '0' and <= '9') or '+' or '/' or '=';
            if (!valid)
            {
                throw IllegalBase64(i);
            }
            filtered.Append(c);
        }
        string text = filtered.ToString();
        int padStart = text.IndexOf('=', StringComparison.Ordinal);
        bool structured = text.Length % 4 == 0
            && (padStart < 0 || (padStart >= text.Length - 2 && text.AsSpan(padStart).IndexOfAnyExcept('=') < 0));
        if (!structured)
        {
            throw IllegalBase64(text.Length);
        }
        return Convert.FromBase64String(text);
    }

    private static CaptchaCryptoException IllegalBase64(int index) =>
        new(string.Create(CultureInfo.InvariantCulture, $"Illegal base64 character: illegal base64 data at input byte {index}"));

    /// <summary>
    /// 对应 Go strings.ToValidUTF8(s, "�")：连续的非法字节只替换成一个字符。
    /// </summary>
    private static string ToValidUtf8(ReadOnlySpan<byte> bytes)
    {
        var builder = new StringBuilder(bytes.Length);
        bool invalidRun = false;
        while (!bytes.IsEmpty)
        {
            System.Buffers.OperationStatus status = Rune.DecodeFromUtf8(bytes, out Rune rune, out int consumed);
            if (status == System.Buffers.OperationStatus.Done)
            {
                builder.Append(rune.ToString());
                invalidRun = false;
            }
            else if (!invalidRun)
            {
                builder.Append('�');
                invalidRun = true;
            }
            bytes = bytes[Math.Max(consumed, 1)..];
        }
        return builder.ToString();
    }

    /// <summary>
    /// Java Double.valueOf(s).intValue()：去掉首尾空白，向零截断，越界饱和，NaN 为 0。
    /// </summary>
    public static bool TryJavaDoubleInt(string value, out int result)
    {
        result = 0;
        string text = value.Trim();
        if (text.Length > 0 && "dDfF".Contains(text[^1], StringComparison.Ordinal))
        {
            text = text[..^1];
        }
        double f;
        switch (text)
        {
            case "NaN" or "+NaN" or "-NaN":
                f = double.NaN;
                break;
            case "Infinity" or "+Infinity":
                f = double.PositiveInfinity;
                break;
            case "-Infinity":
                f = double.NegativeInfinity;
                break;
            default:
                if (text.Length == 0 || text.Any(static c => !char.IsAsciiDigit(c) && "+-.eE".IndexOf(c, StringComparison.Ordinal) < 0))
                {
                    return false;
                }
                // 超出 double 范围的字面量得到 ±Infinity（与 Java 一致）
                if (!double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out f))
                {
                    return false;
                }
                break;
        }
        if (double.IsNaN(f))
        {
            result = 0;
        }
        else if (f >= int.MaxValue)
        {
            result = int.MaxValue;
        }
        else if (f <= int.MinValue)
        {
            result = int.MinValue;
        }
        else
        {
            result = (int)f;
        }
        return true;
    }

    /// <summary>
    /// Java String#split：去掉末尾的空串。
    /// </summary>
    public static string[] JavaSplit(string text, string separator)
    {
        List<string> parts = [.. text.Split(separator)];
        while (parts.Count > 1 && parts[^1].Length == 0)
        {
            parts.RemoveAt(parts.Count - 1);
        }
        if (parts.Count == 1 && parts[0].Length == 0 && text.Length != 0)
        {
            return [];
        }
        return [.. parts];
    }

    /// <summary>
    /// PointVO#parse：手写的宽松解析，格式不对时返回 false（Java JsonUtil.parseObject 捕获异常后返回 null）。
    /// </summary>
    public static bool TryParsePoint(string text, out CaptchaPoint point)
    {
        point = default;
        text = ReplaceFirst(text, ",{", "{");
        text = ReplaceFirst(text, "{", string.Empty);
        text = ReplaceFirst(text, "}", string.Empty);
        text = text.Replace("\"", string.Empty, StringComparison.Ordinal);
        string secretKey = string.Empty;
        string? x = null;
        string? y = null;
        foreach (string item in JavaSplit(text, ","))
        {
            string[] parts = JavaSplit(item, ":");
            if (parts.Length < 2)
            {
                return false;
            }
            switch (parts[0])
            {
                case "x":
                    x = parts[1];
                    break;
                case "y":
                    y = parts[1];
                    break;
                case "secretKey":
                    secretKey = parts[1];
                    break;
            }
        }
        int xv = 0;
        int yv = 0;
        if (x is not null && !TryJavaDoubleInt(x, out xv))
        {
            return false;
        }
        if (y is not null && !TryJavaDoubleInt(y, out yv))
        {
            return false;
        }
        point = new CaptchaPoint(secretKey, xv, yv);
        return true;
    }

    /// <summary>
    /// JsonUtil#parseArray：去掉第一个 [ 与 ]，按 } 拆分逐个解析；解析失败的元素 Ok 为 false。
    /// </summary>
    public static List<CaptchaOptionalPoint> ParsePoints(string text)
    {
        text = ReplaceFirst(text, "[", string.Empty);
        text = ReplaceFirst(text, "]", string.Empty);
        var result = new List<CaptchaOptionalPoint>();
        foreach (string item in JavaSplit(text, "}"))
        {
            bool ok = TryParsePoint(item, out CaptchaPoint point);
            result.Add(new CaptchaOptionalPoint(point, ok));
        }
        return result;
    }

    private static string ReplaceFirst(string text, string oldValue, string newValue)
    {
        int index = text.IndexOf(oldValue, StringComparison.Ordinal);
        return index < 0 ? text : string.Concat(text.AsSpan(0, index), newValue, text.AsSpan(index + oldValue.Length));
    }
}
