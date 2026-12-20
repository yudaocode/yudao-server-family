using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.File;

/// <summary>配置类字段的 Java 类型。</summary>
internal enum ConfigFieldKind
{
    /// <summary>String。</summary>
    String,

    /// <summary>Integer。</summary>
    Int,

    /// <summary>Boolean。</summary>
    Bool,
}

/// <summary>配置类的一个字段，按 Java 声明顺序排列（Jackson 输出顺序）。</summary>
internal sealed record ConfigField(string Name, ConfigFieldKind Kind);

/// <summary>一个存储器的配置类（FileClientConfig 的子类）。</summary>
internal sealed record ConfigClass(int Storage, string Name, ConfigField[] Fields);

/// <summary>
/// 配置读取或转换失败：Java 按系统异常返回。<see cref="JavaName"/> 是 Java 抛出的异常类名（NumberFormatException 或
/// IllegalArgumentException），只用于与 Java 探针对照；消息是固定分类，不带配置里的值（可能含凭据）。
/// </summary>
internal sealed class FileConfigFormatException(string javaName, string message) : Exception(message)
{
    public string JavaName { get; } = javaName;

    public static FileConfigFormatException NumberFormat() => new("NumberFormatException", "文件配置的数字格式不正确");

    public static FileConfigFormatException IllegalArgument(string message) => new("IllegalArgumentException", message);
}

/// <summary>
/// 一个文件存储器的配置（Java FileClientConfig 的某个子类）。值为 null、string、int 或 bool。
/// 输出照 Jackson（<c>@class</c> 在前、其余字段按声明顺序、null 照常输出）：写库用 <see cref="ToJson"/>，响应体由
/// <see cref="FileClientConfigJsonConverter"/> 输出。
/// </summary>
[JsonConverter(typeof(FileClientConfigJsonConverter))]
public sealed class FileClientConfig
{
    private readonly Dictionary<string, object?> _values;

    internal FileClientConfig(ConfigClass configClass, Dictionary<string, object?> values)
    {
        Class = configClass;
        _values = values;
    }

    internal ConfigClass Class { get; }

    public int Storage => Class.Storage;

    internal object? this[string name] => _values.GetValueOrDefault(name);

    internal string? Str(string name) => _values.GetValueOrDefault(name) as string;

    /// <summary>JsonUtils#toJsonString：写入 infra_file_config.config 的文本。</summary>
    public string ToJson()
    {
        var builder = new StringBuilder("{\"@class\":");
        builder.Append(JavaJsonText.Quote(Class.Name));
        foreach (var field in Class.Fields)
        {
            builder.Append(',').Append(JavaJsonText.Quote(field.Name)).Append(':');
            builder.Append(_values.GetValueOrDefault(field.Name) switch
            {
                null => "null",
                string text => JavaJsonText.Quote(text),
                int number => number.ToString(CultureInfo.InvariantCulture),
                bool flag => flag ? "true" : "false",
                var other => throw new InvalidOperationException($"文件配置字段 {field.Name} 的值类型 {other.GetType()} 不支持"),
            });
        }
        return builder.Append('}').ToString();
    }

    internal void WriteTo(Utf8JsonWriter writer)
    {
        writer.WriteStartObject();
        writer.WriteString("@class", Class.Name);
        foreach (var field in Class.Fields)
        {
            writer.WritePropertyName(field.Name);
            switch (_values.GetValueOrDefault(field.Name))
            {
                case null:
                    writer.WriteNullValue();
                    break;
                case string text:
                    writer.WriteStringValue(text);
                    break;
                case int number:
                    writer.WriteNumberValue(number);
                    break;
                case bool flag:
                    writer.WriteBooleanValue(flag);
                    break;
            }
        }
        writer.WriteEndObject();
    }
}

/// <summary>响应体里的 FileClientConfig：<c>@class</c> 在前，其余字段按声明顺序。</summary>
internal sealed class FileClientConfigJsonConverter : JsonConverter<FileClientConfig>
{
    public override FileClientConfig Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        throw new NotSupportedException("FileClientConfig 只用于输出");

    public override void Write(Utf8JsonWriter writer, FileClientConfig value, JsonSerializerOptions options) => value.WriteTo(writer);
}

/// <summary>
/// 配置类的登记、请求里 config 的转换与校验、库里 config 的读取（FileConfigServiceImpl#parseClientConfig 与
/// FileConfigDO.FileClientConfigTypeHandler）。用例与 Go <c>internal/infra/file</c> 相同，来自 hutool 5.8.48、Jackson 2.21.4 实跑
/// （<c>tests/UnitTests/File/testdata/java_probe.jsonl</c>）。
/// </summary>
internal static class FileClientConfigs
{
    private const string ClassPrefix = "cn.iocoder.yudao.module.infra.framework.file.core.client.";

    private static readonly ConfigClass[] Classes =
    [
        new(InfraEnums.FileStorageDb, ClassPrefix + "db.DBFileClientConfig", [new("domain", ConfigFieldKind.String)]),
        new(InfraEnums.FileStorageLocal, ClassPrefix + "local.LocalFileClientConfig",
            [new("basePath", ConfigFieldKind.String), new("domain", ConfigFieldKind.String)]),
        new(InfraEnums.FileStorageFtp, ClassPrefix + "ftp.FtpFileClientConfig",
        [
            new("basePath", ConfigFieldKind.String), new("domain", ConfigFieldKind.String), new("host", ConfigFieldKind.String),
            new("port", ConfigFieldKind.Int), new("username", ConfigFieldKind.String), new("password", ConfigFieldKind.String),
            new("mode", ConfigFieldKind.String),
        ]),
        new(InfraEnums.FileStorageSftp, ClassPrefix + "sftp.SftpFileClientConfig",
        [
            new("basePath", ConfigFieldKind.String), new("domain", ConfigFieldKind.String), new("host", ConfigFieldKind.String),
            new("port", ConfigFieldKind.Int), new("username", ConfigFieldKind.String), new("password", ConfigFieldKind.String),
        ]),
        new(InfraEnums.FileStorageS3, ClassPrefix + "s3.S3FileClientConfig",
        [
            new("endpoint", ConfigFieldKind.String), new("domain", ConfigFieldKind.String), new("bucket", ConfigFieldKind.String),
            new("accessKey", ConfigFieldKind.String), new("accessSecret", ConfigFieldKind.String),
            new("enablePathStyleAccess", ConfigFieldKind.Bool), new("enablePublicAccess", ConfigFieldKind.Bool),
            new("region", ConfigFieldKind.String),
        ]),
    ];

    /// <summary>hutool BooleanUtil.TRUE_SET。</summary>
    private static readonly HashSet<string> HutoolTrue = new(StringComparer.Ordinal)
    {
        "true", "yes", "y", "t", "ok", "1", "on", "是", "对", "真", "對", "√",
    };

    private static readonly JsonWriterOptions CompactWriter = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    public static ConfigClass? ClassOf(int storage) => Array.Find(Classes, item => item.Storage == storage);

    /// <summary>
    /// FileConfigServiceImpl#parseClientConfig：请求里的 config（Map）先经 Jackson 输出，再由 hutool JSONUtil.toBean 转成 storage
    /// 对应的配置类（字段按名称匹配，未知键与 <c>@class</c> 忽略，类型按 hutool 转换），最后校验，违规时报「请求参数不正确」。
    /// storage 不在 FileStorageEnum 里时 Java NPE，按系统异常。
    /// </summary>
    public static FileClientConfig ParseRequest(int storage, JsonElement raw)
    {
        var configClass = ClassOf(storage) ?? throw new InvalidOperationException("未知的文件存储器 " + storage);
        var config = Convert(configClass, ToMap(raw));
        if (Violation(config) is { } message)
        {
            throw ServiceException.InvalidParam(message);
        }
        return config;
    }

    /// <summary>
    /// FileClientConfigTypeHandler#parse：按 <c>@class</c> 的完整类名取配置类；不认识时兼容老版本包路径，按最后一个 <c>.</c> 之后的
    /// 类名取；都取不到时报错（读取该行的接口按系统异常）。
    /// </summary>
    public static FileClientConfig ParseStored(string text)
    {
        JsonElement root;
        try
        {
            var reader = new Utf8JsonReader(Encoding.UTF8.GetBytes(text));
            root = JsonElement.ParseValue(ref reader);
        }
        catch (JsonException)
        {
            throw FileConfigFormatException.IllegalArgument("文件配置 JSON 无法解析");
        }
        if (root.ValueKind != JsonValueKind.Object)
        {
            throw FileConfigFormatException.IllegalArgument("文件配置 JSON 不是对象");
        }
        var map = ToMap(root);
        var typeName = map.TryGetValue("@class", out var type) && type.ValueKind == JsonValueKind.String ? type.GetString()! : "";
        var configClass = Array.Find(Classes, item => item.Name == typeName);
        if (configClass is null)
        {
            var dot = typeName.LastIndexOf('.');
            var simple = dot >= 0 ? typeName[(dot + 1)..] : "";
            if (simple.Length > 0)
            {
                configClass = Array.Find(Classes, item => item.Name.EndsWith("." + simple, StringComparison.Ordinal));
            }
        }
        return configClass is null
            ? throw FileConfigFormatException.IllegalArgument("文件配置缺少或不认识 FileClientConfig 类型")
            : Convert(configClass, map);
    }

    /// <summary>Jackson 读成 LinkedHashMap：重复的键取后一个。</summary>
    internal static Dictionary<string, JsonElement> ToMap(JsonElement element)
    {
        var map = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        foreach (var property in element.EnumerateObject())
        {
            map[property.Name] = property.Value;
        }
        return map;
    }

    internal static FileClientConfig Convert(ConfigClass configClass, IReadOnlyDictionary<string, JsonElement> raw)
    {
        var values = new Dictionary<string, object?>(configClass.Fields.Length, StringComparer.Ordinal);
        foreach (var field in configClass.Fields)
        {
            values[field.Name] = raw.TryGetValue(field.Name, out var value) ? ConvertField(field.Kind, value) : null;
        }
        return new FileClientConfig(configClass, values);
    }

    /// <summary>
    /// hutool Convert（JSONUtil.toBean 的字段转换）：
    /// <list type="bullet">
    /// <item>String：字符串原样；数字按 JSON 原文（浮点按 Java Double#toString 再按 BigDecimal#toString）；布尔转文本；对象、数组转紧凑 JSON；</item>
    /// <item>Integer：数字取 int（整数取低 32 位，小数向零截断）；布尔 1/0；字符串去空白后为空是 null，<c>0x</c> 开头按十六进制，
    /// 含 e/E 报错，其余先按 Integer#parseInt、再按 DecimalFormat 取开头的数字；对象、数组报错；</item>
    /// <item>Boolean：数字非 0 为 true；字符串去空白、转小写后在 hutool BooleanUtil 的真值表里为 true，否则 false。</item>
    /// </list>
    /// </summary>
    private static object? ConvertField(ConfigFieldKind kind, JsonElement value)
    {
        if (value.ValueKind == JsonValueKind.Null)
        {
            return null;
        }
        return kind switch
        {
            ConfigFieldKind.String => ConvertString(value),
            ConfigFieldKind.Int => ConvertInt(value),
            _ => ConvertBool(value),
        };
    }

    private static string ConvertString(JsonElement value)
    {
        switch (value.ValueKind)
        {
            case JsonValueKind.String:
                return value.GetString()!;
            case JsonValueKind.True:
                return "true";
            case JsonValueKind.False:
                return "false";
            case JsonValueKind.Number:
                // Java 先由 Jackson 读成 Map 再写回 JSON，hutool 再读：整数照写（-0 读成 Integer 0）；小数读成 Double、按 Double#toString
                // 写出，hutool 把含小数点或指数的数读成 BigDecimal、转字符串用 BigDecimal#toString；溢出的 Double 由 Jackson 写成 Infinity
                var text = value.GetRawText();
                if (IsJsonInteger(text))
                {
                    return text == "-0" ? "0" : text;
                }
                var number = double.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture);
                if (double.IsInfinity(number))
                {
                    return JavaJsonText.DoubleString(number);
                }
                return number == 0 ? "0.0" : BigDecimalString(JavaJsonText.DoubleString(number));
            default:
                using (var stream = new MemoryStream())
                {
                    using (var writer = new Utf8JsonWriter(stream, CompactWriter))
                    {
                        value.WriteTo(writer);
                    }
                    return Encoding.UTF8.GetString(stream.ToArray());
                }
        }
    }

    /// <summary>
    /// Java <c>new BigDecimal(text).toString()</c>，text 是 Double#toString 的输出：未标度值是去掉小数点的全部数字，标度是小数位数减去
    /// 指数；标度不小于 0 且调整指数不小于 -6 时用定点写法，否则写成 <c>d.dddE±n</c>。
    /// </summary>
    internal static string BigDecimalString(string text)
    {
        var sign = "";
        if (text.StartsWith('-'))
        {
            sign = "-";
            text = text[1..];
        }
        var e = text.IndexOf('E', StringComparison.Ordinal);
        var mantissa = e >= 0 ? text[..e] : text;
        var exponent = e >= 0 ? int.Parse(text[(e + 1)..], CultureInfo.InvariantCulture) : 0;
        var dot = mantissa.IndexOf('.', StringComparison.Ordinal);
        var whole = dot >= 0 ? mantissa[..dot] : mantissa;
        var fraction = dot >= 0 ? mantissa[(dot + 1)..] : "";
        var digits = (whole + fraction).TrimStart('0');
        if (digits.Length == 0)
        {
            digits = "0";
        }
        var scale = fraction.Length - exponent;
        var adjusted = digits.Length - 1 - scale;
        if (scale >= 0 && adjusted >= -6)
        {
            if (scale == 0)
            {
                return sign + digits;
            }
            if (digits.Length <= scale)
            {
                digits = new string('0', scale - digits.Length + 1) + digits;
            }
            return sign + digits[..^scale] + "." + digits[^scale..];
        }
        var result = digits[..1];
        if (digits.Length > 1)
        {
            result += "." + digits[1..];
        }
        return sign + result + (adjusted >= 0 ? "E+" : "E") + adjusted.ToString(CultureInfo.InvariantCulture);
    }

    private static bool IsJsonInteger(string text) => text.AsSpan().IndexOfAny(".eE") < 0;

    private static int? ConvertInt(JsonElement value)
    {
        switch (value.ValueKind)
        {
            case JsonValueKind.True:
                return 1;
            case JsonValueKind.False:
                return 0;
            case JsonValueKind.Number:
                return NumberToInt(value.GetRawText());
            case JsonValueKind.String:
                var text = HutoolTrim(value.GetString()!);
                if (text.Length == 0)
                {
                    return null;
                }
                if (text.Length >= 2 && text[..2].Equals("0x", StringComparison.OrdinalIgnoreCase))
                {
                    return ParseJavaHexInt(text[2..]) ?? throw FileConfigFormatException.NumberFormat();
                }
                if (text.AsSpan().IndexOfAny('e', 'E') >= 0)
                {
                    throw FileConfigFormatException.NumberFormat();
                }
                if (StringUtils.ParseInt(text, 32) is { } parsed)
                {
                    return (int)parsed;
                }
                return DecimalFormatInt(text);
            default:
                throw FileConfigFormatException.NumberFormat();
        }
    }

    /// <summary>JSON 数字转 Integer：整数取低 32 位（Long/BigInteger#intValue），小数向零截断。</summary>
    private static int NumberToInt(string text)
    {
        if (IsJsonInteger(text))
        {
            var number = BigInteger.Parse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
            return unchecked((int)(uint)(number & uint.MaxValue));
        }
        return JavaDoubleToInt(double.Parse(text, NumberStyles.Float, CultureInfo.InvariantCulture));
    }

    /// <summary>Java <c>(int) double</c>：向零截断，越界取边界，NaN 为 0。</summary>
    private static int JavaDoubleToInt(double value) => value switch
    {
        double.NaN => 0,
        >= int.MaxValue => int.MaxValue,
        <= int.MinValue => int.MinValue,
        _ => (int)value,
    };

    /// <summary>Integer.parseInt(text, 16)：可带一个正负号，数字是十六进制（含全角字母数字），超出范围失败。</summary>
    private static int? ParseJavaHexInt(string text)
    {
        var negative = false;
        var index = 0;
        if (text.Length > 0 && (text[0] == '+' || text[0] == '-'))
        {
            negative = text[0] == '-';
            index = 1;
        }
        if (index >= text.Length)
        {
            return null;
        }
        long value = 0;
        for (; index < text.Length; index++)
        {
            var digit = JavaHexDigit(text[index]);
            if (digit < 0)
            {
                return null;
            }
            value = value * 16 + digit;
            if (value > 1L << 31)
            {
                return null;
            }
        }
        if (negative)
        {
            value = -value;
        }
        return value is > int.MaxValue or < int.MinValue ? null : (int)value;
    }

    private static int JavaHexDigit(char c)
    {
        var digit = StringUtils.Digit(c);
        if (digit >= 0)
        {
            return digit;
        }
        return c switch
        {
            >= 'a' and <= 'f' => c - 'a' + 10,
            >= 'A' and <= 'F' => c - 'A' + 10,
            >= 'ａ' and <= 'ｆ' => c - 'ａ' + 10,
            >= 'Ａ' and <= 'Ｆ' => c - 'Ａ' + 10,
            _ => -1,
        };
    }

    /// <summary>
    /// hutool NumberUtil.parseNumber（NumberFormat.getInstance().parse）后取 intValue：可选的 <c>-</c>，数字（可夹 <c>,</c> 分组），可选的
    /// <c>.</c> 与小数；只取开头能解析的部分，一个数字都没有时报错。整数且在 long 范围内时按 Long（intValue 取低 32 位），否则按 Double。
    /// </summary>
    private static int DecimalFormatInt(string text)
    {
        var i = 0;
        var negative = false;
        if (i < text.Length && text[i] == '-')
        {
            negative = true;
            i++;
        }
        var integer = new StringBuilder();
        var fraction = new StringBuilder();
        var digits = 0;
        for (; i < text.Length; i++)
        {
            if (text[i] == ',')
            {
                continue;
            }
            var digit = StringUtils.Digit(text[i]);
            if (digit < 0)
            {
                break;
            }
            integer.Append((char)('0' + digit));
            digits++;
        }
        if (i < text.Length && text[i] == '.')
        {
            for (i++; i < text.Length; i++)
            {
                var digit = StringUtils.Digit(text[i]);
                if (digit < 0)
                {
                    break;
                }
                fraction.Append((char)('0' + digit));
                digits++;
            }
        }
        if (digits == 0)
        {
            throw FileConfigFormatException.NumberFormat();
        }
        var whole = integer.Length == 0 ? "0" : integer.ToString();
        if (fraction.ToString().Trim('0').Length == 0
            && BigInteger.Parse(whole, CultureInfo.InvariantCulture) is var big && big >= long.MinValue && big <= long.MaxValue)
        {
            var longValue = (long)big;
            return unchecked((int)(negative ? -longValue : longValue));
        }
        var number = double.Parse(whole + "." + fraction + "0", CultureInfo.InvariantCulture);
        return JavaDoubleToInt(negative ? -number : number);
    }

    private static bool ConvertBool(JsonElement value) => value.ValueKind switch
    {
        JsonValueKind.True => true,
        JsonValueKind.False => false,
        JsonValueKind.Number => double.Parse(value.GetRawText(), NumberStyles.Float, CultureInfo.InvariantCulture) != 0,
        JsonValueKind.String => HutoolTrue.Contains(HutoolTrim(value.GetString()!).ToLowerInvariant()),
        _ => false,
    };

    /// <summary>hutool StrUtil.trim：去掉首尾的空白字符（CharUtil.isBlankChar）。</summary>
    private static string HutoolTrim(string text)
    {
        var start = 0;
        var end = text.Length;
        while (start < end && StringUtils.IsBlankChar(text[start]))
        {
            start++;
        }
        while (end > start && StringUtils.IsBlankChar(text[end - 1]))
        {
            end--;
        }
        return text[start..end];
    }

    /// <summary>
    /// ValidationUtils#validate 对配置类的校验，返回第一条违规的文案（Hibernate 的违规集合没有固定顺序，这里按字段声明顺序取第一条，
    /// S3 的七牛域名检查排最后），全部通过时为 null。
    /// </summary>
    internal static string? Violation(FileClientConfig config)
    {
        string? NotEmpty(string name, string message) => string.IsNullOrEmpty(config.Str(name)) ? message : null;
        string? NotNull(string name, string message) => config[name] is null ? message : null;
        string? Url(string name, string message) =>
            config.Str(name) is { Length: > 0 } text && !UrlSpec.CanParse(text) ? message : null;
        var checks = config.Storage switch
        {
            InfraEnums.FileStorageDb => new List<string?> { NotEmpty("domain", "domain 不能为空"), Url("domain", "domain 必须是 URL 格式") },
            InfraEnums.FileStorageLocal => new List<string?>
            {
                NotEmpty("basePath", "基础路径不能为空"), NotEmpty("domain", "domain 不能为空"), Url("domain", "domain 必须是 URL 格式"),
            },
            InfraEnums.FileStorageFtp or InfraEnums.FileStorageSftp => new List<string?>
            {
                NotEmpty("basePath", "基础路径不能为空"), NotEmpty("domain", "domain 不能为空"), Url("domain", "domain 必须是 URL 格式"),
                NotEmpty("host", "host 不能为空"), NotNull("port", "port 不能为空"), NotEmpty("username", "用户名不能为空"),
                NotEmpty("password", "密码不能为空"),
                config.Storage == InfraEnums.FileStorageFtp ? NotEmpty("mode", "连接模式不能为空") : null,
            },
            InfraEnums.FileStorageS3 => new List<string?>
            {
                NotNull("endpoint", "endpoint 不能为空"), Url("domain", "domain 必须是 URL 格式"), NotNull("bucket", "bucket 不能为空"),
                NotNull("accessKey", "accessKey 不能为空"), NotNull("accessSecret", "accessSecret 不能为空"),
                NotNull("enablePathStyleAccess", "enablePathStyleAccess 不能为空"), NotNull("enablePublicAccess", "是否公开访问不能为空"),
                // @AssertTrue isDomainValid：七牛的 endpoint 必须配置 domain
                (config.Str("endpoint") ?? "").Contains("qiniucs.com", StringComparison.Ordinal) && string.IsNullOrEmpty(config.Str("domain"))
                    ? "domain 不能为空"
                    : null,
            },
            _ => new List<string?>(),
        };
        return checks.FirstOrDefault(message => message is not null);
    }
}
