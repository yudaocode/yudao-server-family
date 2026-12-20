using System.Security.Cryptography;
using System.Text;

namespace Yudao.Framework.Db;

/// <summary>
/// 字段加密（Java <c>EncryptTypeHandler</c>：hutool 5.8.48 <c>SecureUtil.aes(密钥字节)</c>，即 AES/ECB/PKCS5Padding）。
/// 写入为标准 Base64；读取按 hutool <c>SecureUtil.decode</c> 先认十六进制、否则按 hutool 的宽松 Base64 解码。与 Go
/// <c>framework/db.Encryptor</c> 同一套规则与用例。
/// </summary>
public sealed class FieldEncryptor
{
    /// <summary>Java application.yaml 的 <c>mybatis-plus.encryptor.password</c>。</summary>
    public const string DefaultPassword = "XDV71a+xqStEA3WH";

    private const int BlockSize = 16;

    private const sbyte Padding = -2;

    private readonly byte[] _key;

    /// <summary>
    /// 用密钥的 UTF-8 字节作 AES 密钥，长度只能是 16、24、32 字节。Java 在第一次读写加密字段时才构造，长度不对时那次读写
    /// 报错；这里在启动时检查。
    /// </summary>
    public FieldEncryptor(string password)
    {
        if (string.IsNullOrEmpty(password))
        {
            throw new ArgumentException("字段加密的密钥不能为空", nameof(password));
        }
        _key = Encoding.UTF8.GetBytes(password);
        if (_key.Length is not (16 or 24 or 32))
        {
            throw new ArgumentException($"字段加密的密钥只能是 16、24、32 字节，实际 {_key.Length} 字节", nameof(password));
        }
    }

    /// <summary><c>AES#encryptBase64</c>：UTF-8 字节 PKCS5 填充后逐块加密，标准 Base64（带 <c>=</c>）。</summary>
    public string EncryptBase64(string plain)
    {
        using var aes = Aes.Create();
        aes.Key = _key;
        return Convert.ToBase64String(aes.EncryptEcb(Encoding.UTF8.GetBytes(plain), PaddingMode.PKCS7));
    }

    /// <summary>
    /// <c>AES#decryptStr</c>：全是十六进制字符时按十六进制（奇数位前补 0），否则按 hutool <c>Base64Decoder</c>；解密结果按
    /// UTF-8 解释。密文不合法、填充错误时抛 <see cref="CryptographicException"/>（Java 抛 CryptoException 等，按系统异常处理）。
    /// </summary>
    public string DecryptStr(string value)
    {
        var data = IsHex(value) ? Convert.FromHexString(value.Length % 2 == 1 ? "0" + value : value) : HutoolBase64Decode(value);
        if (data.Length == 0)
        {
            return "";
        }
        if (data.Length % BlockSize != 0)
        {
            throw new CryptographicException("密文长度不是 AES 块大小的整数倍");
        }
        using var aes = Aes.Create();
        aes.Key = _key;
        var plain = aes.DecryptEcb(data, PaddingMode.None);
        var padding = plain[^1];
        if (padding is 0 or > BlockSize || plain.AsSpan(plain.Length - padding).ContainsAnyExcept(padding))
        {
            throw new CryptographicException("密文的 PKCS5 填充不正确");
        }
        return Encoding.UTF8.GetString(plain, 0, plain.Length - padding);
    }

    private static bool IsHex(string value) => value.Length > 0 && value.All(char.IsAsciiHexDigit);

    /// <summary>
    /// hutool <c>Base64Decoder.DECODE_TABLE</c>：同时认标准与 URL 安全字母表，<c>=</c> 为 -2，其它为 -1；只覆盖到 <c>z</c>（0x7a）。
    /// </summary>
    private static readonly sbyte[] DecodeTable = BuildDecodeTable();

    private static sbyte[] BuildDecodeTable()
    {
        var table = new sbyte[0x7b];
        Array.Fill(table, (sbyte)-1);
        const string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
        for (var i = 0; i < alphabet.Length; i++)
        {
            table[alphabet[i]] = (sbyte)i;
        }
        table['+'] = table['-'] = 62;
        table['/'] = table['_'] = 63;
        table['='] = Padding;
        return table;
    }

    /// <summary>
    /// hutool 5.8.48 <c>Base64Decoder#decode</c>（输入先按 UTF-8 转字节）：跳过表外与 <c>=</c> 等无效字节（Java 的负字节即 0x80
    /// 以上），每 4 个有效字符一组，不足时按填充处理；0x7b 到 0x7f 的字节超出解码表，Java 抛 ArrayIndexOutOfBoundsException。
    /// </summary>
    internal static byte[] HutoolBase64Decode(string value)
    {
        var input = Encoding.UTF8.GetBytes(value);
        var pos = 0;
        int Next()
        {
            while (pos < input.Length)
            {
                var b = input[pos++];
                if (b < 0x80)
                {
                    if (b >= DecodeTable.Length)
                    {
                        throw new CryptographicException($"Base64 解码表不含字节 0x{b:x2}");
                    }
                    if (DecodeTable[b] > -1)
                    {
                        return DecodeTable[b];
                    }
                }
            }
            return Padding;
        }
        var output = new List<byte>(input.Length * 3 / 4);
        while (pos < input.Length)
        {
            var s0 = Next();
            var s1 = Next();
            var s2 = Next();
            var s3 = Next();
            if (s1 != Padding)
            {
                output.Add((byte)((s0 << 2) | (s1 >> 4)));
            }
            if (s2 != Padding)
            {
                output.Add((byte)(((s1 & 0xf) << 4) | (s2 >> 2)));
            }
            if (s3 != Padding)
            {
                output.Add((byte)(((s2 & 3) << 6) | s3));
            }
        }
        return [.. output];
    }
}
