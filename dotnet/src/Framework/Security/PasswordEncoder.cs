namespace Yudao.Framework.Security;

/// <summary>
/// 对应 Java <c>new BCryptPasswordEncoder(yudao.security.password-encoder-length)</c>，强度默认 4（SecurityProperties）。
/// 校验 Java 写入的 <c>$2a$</c> 哈希、生成 <c>$2a$</c> 哈希；与 Java 的双向互认见 dotnet/AGENTS.md 待验项。
/// </summary>
public sealed class PasswordEncoder(int strength = 4)
{
    public string Encode(string raw) => BCrypt.Net.BCrypt.HashPassword(raw, strength);

    /// <summary>
    /// Spring BCryptPasswordEncoder#matches：哈希为空或格式不合法时返回 false。
    /// </summary>
    public static bool Matches(string? raw, string? encoded)
    {
        if (raw is null || string.IsNullOrEmpty(encoded))
        {
            return false;
        }
        try
        {
            return BCrypt.Net.BCrypt.Verify(raw, encoded);
        }
        catch (BCrypt.Net.SaltParseException)
        {
            return false;
        }
        catch (ArgumentException)
        {
            return false;
        }
    }
}
