using System.Collections.Concurrent;
using System.Globalization;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// 按固定 Java DTO 的字段类型解析 JSON 请求体，复刻 Jackson 2.21.4 的默认标量转换与 yudao GlobalExceptionHandler
/// 的错误文案（规则与用例取自 Go <c>web.DecodeJSON</c>，Go 已逐条对照 Jackson 实跑）：
/// <list type="bullet">
/// <item>String：字符串原样（含空串、"null"）；数字保留原文、布尔转文本；对象、数组报「请求参数类型错误:字段」。</item>
/// <item>C# 的 <c>int?</c>、<c>long?</c>、<c>bool?</c> 对应 Java 盒装类型，按下面两条得到 null；<c>int</c>、<c>long</c>、<c>bool</c>
/// 对应基本类型，得到 null 时取 0 / false。</item>
/// <item>Integer / Long：JSON 整数原样，超出范围按系统异常；浮点先按未截断的值判断范围再向零截断。字符串按 Java
/// String#trim 后：空串与 "null" 为 null；按 parseInt / parseLong（BMP 内 Unicode 十进制数字都算）；失败报
/// 「请求参数类型错误:去空白后的原值」。布尔、对象、数组报「请求参数类型错误:字段」。</item>
/// <item>Boolean：布尔；JSON 整数非 0 为 true；浮点报「请求参数类型错误:字段」；字符串 trim 后 true/True/TRUE、
/// false/False/FALSE，空串与 "null" 为 null，其它报「请求参数类型错误:去空白后的原值」。</item>
/// <item>LocalDateTime（<c>DateTime?</c>）：按 yudao TimestampLocalDateTimeDeserializer，规则见 <see cref="JavaLocalDateTime"/>。</item>
/// <item>LocalDate（<c>DateOnly?</c>）：按 jsr310 LocalDateDeserializer，规则见 <c>ReadLocalDate</c>。</item>
/// <item>成员按文档顺序处理，第一个错误即返回、之后的输入不再看；同名成员最后一个生效；未知成员跳过；根对象之后的输入不解析。</item>
/// <item>开头的 UTF-8 BOM 跳过。空请求体与 null：「请求参数类型错误: request body 缺失」；只有空白：「请求参数类型错误」；
/// 根值不是对象：「请求参数类型错误」；语法错误抛 <see cref="JsonException"/>，按系统异常。</item>
/// </list>
/// 集合字段只接受 JSON 数组，含 null 成员时按系统异常拒绝（不保存 null 成员，见 dotnet/AGENTS.md「与 Java 的差异」）；
/// 元素类型声明为可空（如 <c>List&lt;long?&gt;</c>）或标注 <see cref="KeepNullMembersAttribute"/> 的字段保留 null 成员，由接口按 Java 对
/// null 成员的结果处理。
/// </summary>
public static class JavaJsonBody
{
    private static readonly ConcurrentDictionary<Type, Dictionary<string, PropertyInfo>> Properties = new();

    /// <summary>字段是否标注 <see cref="KeepNullMembersAttribute"/>。</summary>
    private static readonly ConcurrentDictionary<PropertyInfo, bool> KeepNullMembers = new();

    /// <param name="type">请求体 DTO 类型。</param>
    /// <param name="body">请求体字节。</param>
    /// <param name="timeZone">LocalDateTime 字段按它换算时间戳与带偏移的 ISO 时间；为 null 时请求体不能含 DateTime 字段。</param>
    public static object Read(Type type, ReadOnlySpan<byte> body, TimeZoneInfo? timeZone = null)
    {
        if (body.IsEmpty)
        {
            throw BodyMissing();
        }
        if (body.StartsWith("\uFEFF"u8))
        {
            body = body[3..];
        }
        if (IsJsonWhitespace(body))
        {
            throw ServiceException.TypeMismatch(null);
        }
        // 嵌套上限同 Jackson StreamReadConstraints（1000 层），超出按系统异常
        var reader = new Utf8JsonReader(body, new JsonReaderOptions
        {
            CommentHandling = JsonCommentHandling.Disallow,
            MaxDepth = JavaJsonValue.MaxDepth,
        });
        reader.Read();
        if (reader.TokenType == JsonTokenType.Null)
        {
            throw BodyMissing();
        }
        return ReadObject(type, ref reader, "", timeZone);
    }

    private static ServiceException BodyMissing() =>
        new(GlobalErrorCodes.BadRequest.Code, "请求参数类型错误: request body 缺失");

    private static bool IsJsonWhitespace(ReadOnlySpan<byte> body)
    {
        foreach (var b in body)
        {
            if (b is not ((byte)' ' or (byte)'\t' or (byte)'\r' or (byte)'\n'))
            {
                return false;
            }
        }
        return true;
    }

    private static object ReadObject(Type type, ref Utf8JsonReader reader, string prefix, TimeZoneInfo? timeZone)
    {
        if (reader.TokenType != JsonTokenType.StartObject)
        {
            throw ServiceException.TypeMismatch(prefix.Length == 0 ? null : prefix);
        }
        var target = Activator.CreateInstance(type)
            ?? throw new InvalidOperationException($"无法创建请求体类型 {type}");
        var properties = Properties.GetOrAdd(type, BuildProperties);
        while (true)
        {
            reader.Read();
            if (reader.TokenType == JsonTokenType.EndObject)
            {
                return target;
            }
            var name = reader.GetString()!;
            reader.Read();
            if (!properties.TryGetValue(name, out var property))
            {
                reader.Skip();
                continue;
            }
            var path = prefix.Length == 0 ? name : prefix + "." + name;
            var keepNullMembers = KeepNullMembers.GetOrAdd(property, static p => p.GetCustomAttribute<KeepNullMembersAttribute>() is not null);
            property.SetValue(target, ReadValue(property.PropertyType, ref reader, path, timeZone, keepNullMembers));
        }
    }

    private static Dictionary<string, PropertyInfo> BuildProperties(Type type)
    {
        var result = new Dictionary<string, PropertyInfo>(StringComparer.Ordinal);
        foreach (var property in type.GetProperties(BindingFlags.Instance | BindingFlags.Public))
        {
            if (!property.CanWrite || property.GetCustomAttribute<JsonIgnoreAttribute>() is not null)
            {
                continue;
            }
            var name = property.GetCustomAttribute<JsonPropertyNameAttribute>()?.Name
                ?? JsonNamingPolicy.CamelCase.ConvertName(property.Name);
            result[name] = property;
        }
        return result;
    }

    private static object? ReadValue(Type type, ref Utf8JsonReader reader, string path, TimeZoneInfo? timeZone, bool keepNullMembers = false)
    {
        var underlying = Nullable.GetUnderlyingType(type);
        if (underlying is not null)
        {
            if (reader.TokenType == JsonTokenType.Null)
            {
                return null;
            }
            // Java 盒装 Integer / Long / Boolean：空串与 "null" 得到 null，不能落到下面基本类型的 0 / false
            if (underlying == typeof(int))
            {
                return (int?)ReadInteger(ref reader, path, 32);
            }
            if (underlying == typeof(long))
            {
                return ReadInteger(ref reader, path, 64);
            }
            if (underlying == typeof(bool))
            {
                return ReadBoolean(ref reader, path);
            }
            if (underlying == typeof(DateTime))
            {
                return ReadDateTime(ref reader, path, timeZone);
            }
            if (underlying == typeof(DateOnly))
            {
                return ReadLocalDate(ref reader, path);
            }
            return ReadValue(underlying, ref reader, path, timeZone);
        }
        if (type == typeof(string))
        {
            return ReadString(ref reader, path);
        }
        if (type == typeof(int))
        {
            return (int?)ReadInteger(ref reader, path, 32) ?? 0;
        }
        if (type == typeof(long))
        {
            return ReadInteger(ref reader, path, 64) ?? 0L;
        }
        if (type == typeof(bool))
        {
            return ReadBoolean(ref reader, path) ?? false;
        }
        if (type == typeof(JsonElement))
        {
            // Map<String, Object>（如 FileConfigSaveReqVO.config）：只接受 JSON 对象，取原样的 JSON 交给调用方按 Jackson 读成 Map
            // 的规则处理（重复键取后一个）；字符串、数字、数组等按类型错误
            RequireMapObject(ref reader, path);
            return JsonElement.ParseValue(ref reader);
        }
        if (type == typeof(JavaJsonValue))
        {
            // 需要键顺序与值的 Java 类型的 Map<String, Object>（如站内信的 templateParams）
            if (reader.TokenType == JsonTokenType.Null)
            {
                return null;
            }
            RequireMapObject(ref reader, path);
            return JavaJsonValue.FromElement(JsonElement.ParseValue(ref reader));
        }
        if (TryGetElementType(type, out var elementType))
        {
            return ReadCollection(type, elementType, ref reader, path, timeZone, keepNullMembers);
        }
        if (type.IsClass && type.GetConstructor(Type.EmptyTypes) is not null)
        {
            return reader.TokenType == JsonTokenType.Null ? null : ReadObject(type, ref reader, path, timeZone);
        }
        throw new NotSupportedException($"请求体字段 {path} 的类型 {type} 还没有对照 Jackson 的转换规则");
    }

    /// <summary>
    /// LocalDateTime 字段（声明为 <c>DateTime?</c>）：按 Jackson <c>p.getText()</c> 取文本交给 <see cref="JavaLocalDateTime"/>。
    /// 字符串取原值、数字取原文；布尔、对象、数组的文本都解析失败，按系统异常。
    /// </summary>
    private static DateTime? ReadDateTime(ref Utf8JsonReader reader, string path, TimeZoneInfo? timeZone)
    {
        var zone = timeZone ?? throw new InvalidOperationException($"请求体字段 {path} 是 LocalDateTime，解析时未提供时区");
        var text = reader.TokenType switch
        {
            JsonTokenType.String => reader.GetString(),
            JsonTokenType.Number => Encoding.UTF8.GetString(reader.ValueSpan),
            _ => throw new InvalidOperationException($"请求体字段 {path} 不是可解析的时间"),
        };
        return JavaLocalDateTime.Parse(text, zone, path);
    }

    /// <summary>
    /// LocalDate 字段（声明为 <c>DateOnly?</c>，代码生成的原生 DATE 列）：按 jsr310 <c>LocalDateDeserializer</c>（yudao 注册的 INSTANCE，宽松）。
    /// 字符串按 Java String#trim，空串为 null，其余规则见 <see cref="JavaLocalDateConverter.TryParseText"/>，解析失败报「请求参数类型错误:去空白后的原值」
    /// （InvalidFormatException）；整数按纪元日；数组 <c>[]</c> 为 null，<c>[年,月,日]</c> 后须结束，首项不是整数或没有结束报「请求参数类型错误:字段」
    /// （MismatchedInputException）；月、日不是整数（Jackson 取 -1）或日期无效、纪元日越界按系统异常；布尔、对象、小数报「请求参数类型错误:字段」。
    /// </summary>
    private static DateOnly? ReadLocalDate(ref Utf8JsonReader reader, string path)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.String:
                var text = StringUtils.Trim(reader.GetString()!);
                if (text.Length == 0)
                {
                    return null;
                }
                return JavaLocalDateConverter.TryParseText(text, out var parsed) ? parsed : throw ServiceException.TypeMismatch(text);
            case JsonTokenType.Number when reader.TryGetInt64(out var epochDay):
                return JavaLocalDateConverter.TryFromEpochDay(epochDay, out var fromEpoch)
                    ? fromEpoch
                    : throw new InvalidOperationException($"请求体字段 {path} 的纪元日超出日期范围");
            case JsonTokenType.StartArray:
                reader.Read();
                if (reader.TokenType == JsonTokenType.EndArray)
                {
                    return null;
                }
                if (reader.TokenType != JsonTokenType.Number || !reader.TryGetInt32(out var year))
                {
                    throw ServiceException.TypeMismatch(path);
                }
                var month = NextIntOrMinusOne(ref reader, path);
                var day = NextIntOrMinusOne(ref reader, path);
                reader.Read();
                if (reader.TokenType != JsonTokenType.EndArray)
                {
                    throw ServiceException.TypeMismatch(path);
                }
                try
                {
                    return new DateOnly(year, month, day);
                }
                catch (ArgumentOutOfRangeException)
                {
                    throw new InvalidOperationException($"请求体字段 {path} 不是有效日期");
                }
            default:
                throw ServiceException.TypeMismatch(path);
        }
    }

    /// <summary>
    /// Jackson <c>nextIntValue(-1)</c>：下一个记号是 int 范围的整数时取它，否则 -1。数组提前结束时 Jackson 最终报「Expected array to end」
    /// （MismatchedInputException），这里直接报「请求参数类型错误:字段」；嵌套的对象、数组按系统异常，不再往下解析。
    /// </summary>
    private static int NextIntOrMinusOne(ref Utf8JsonReader reader, string path)
    {
        reader.Read();
        if (reader.TokenType == JsonTokenType.EndArray)
        {
            throw ServiceException.TypeMismatch(path);
        }
        if (reader.TokenType is JsonTokenType.StartObject or JsonTokenType.StartArray)
        {
            throw new InvalidOperationException($"请求体字段 {path} 的 LocalDate 数组应为 [年,月,日]");
        }
        return reader.TokenType == JsonTokenType.Number && reader.TryGetInt32(out var value) ? value : -1;
    }

    /// <summary>
    /// String 字段。
    /// </summary>
    private static string? ReadString(ref Utf8JsonReader reader, string path) => reader.TokenType switch
    {
        JsonTokenType.Null => null,
        JsonTokenType.String => reader.GetString(),
        JsonTokenType.Number => Encoding.UTF8.GetString(reader.ValueSpan),
        JsonTokenType.True => "true",
        JsonTokenType.False => "false",
        _ => throw ServiceException.TypeMismatch(path),
    };

    /// <summary>
    /// Integer（bits=32）/ Long（bits=64）字段；null 表示按 Jackson 规则得到 null。
    /// </summary>
    private static long? ReadInteger(ref Utf8JsonReader reader, string path, int bits)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.Null:
                return null;
            case JsonTokenType.Number:
                return JsonNumberToInt(Encoding.UTF8.GetString(reader.ValueSpan), bits)
                    // 日志只记字段路径与分类，不带原值
                    ?? throw new InvalidOperationException($"字段 {path} 的数值超出 {(bits == 32 ? "Integer" : "Long")} 范围");
            case JsonTokenType.String:
                var text = StringUtils.Trim(reader.GetString()!);
                if (text.Length == 0 || text == "null")
                {
                    return null;
                }
                return StringUtils.ParseInt(text, bits) ?? throw ServiceException.TypeMismatch(text);
            default:
                throw ServiceException.TypeMismatch(path);
        }
    }

    /// <summary>
    /// Boolean 字段；null 表示按 Jackson 规则得到 null。
    /// </summary>
    private static bool? ReadBoolean(ref Utf8JsonReader reader, string path)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.Null:
                return null;
            case JsonTokenType.True:
                return true;
            case JsonTokenType.False:
                return false;
            case JsonTokenType.Number:
                var number = Encoding.UTF8.GetString(reader.ValueSpan);
                if (!IsIntegerLiteral(number))
                {
                    throw ServiceException.TypeMismatch(path);
                }
                return number.TrimStart('-').Trim('0').Length > 0;
            case JsonTokenType.String:
                var text = StringUtils.Trim(reader.GetString()!);
                return text switch
                {
                    "" or "null" => null,
                    "true" or "True" or "TRUE" => true,
                    "false" or "False" or "FALSE" => false,
                    _ => throw ServiceException.TypeMismatch(text),
                };
            default:
                throw ServiceException.TypeMismatch(path);
        }
    }

    /// <summary>
    /// <c>Map&lt;String, Object&gt;</c> 字段收到的不是 JSON 对象（Jackson 2.21.4 实跑，见 Go <c>TestDecodeMapFieldsMatchJackson</c>）：
    /// 空串与只含不大于 U+0020 字符的字符串报「请求参数类型错误:」（InvalidFormatException 的原值是空串），其它字符串、数字、
    /// 布尔、数组报「请求参数类型错误:字段」。
    /// </summary>
    private static void RequireMapObject(ref Utf8JsonReader reader, string path)
    {
        if (reader.TokenType == JsonTokenType.StartObject)
        {
            return;
        }
        if (reader.TokenType == JsonTokenType.String && reader.GetString()!.All(c => c <= ' '))
        {
            throw ServiceException.TypeMismatch("");
        }
        throw ServiceException.TypeMismatch(path);
    }

    private static bool TryGetElementType(Type type, out Type elementType)
    {
        if (type.IsGenericType)
        {
            var definition = type.GetGenericTypeDefinition();
            if (definition == typeof(List<>) || definition == typeof(HashSet<>)
                || definition == typeof(IList<>) || definition == typeof(ISet<>)
                || definition == typeof(IReadOnlyList<>) || definition == typeof(ICollection<>))
            {
                elementType = type.GetGenericArguments()[0];
                return true;
            }
        }
        elementType = typeof(void);
        return false;
    }

    /// <summary>
    /// 集合字段：只接受 JSON 数组（Jackson 默认不开 ACCEPT_SINGLE_VALUE_AS_ARRAY），元素按标量规则逐个转换，路径为「字段[下标]」。
    /// </summary>
    private static object? ReadCollection(Type type, Type elementType, ref Utf8JsonReader reader, string path, TimeZoneInfo? timeZone,
        bool keepNullMembers)
    {
        if (reader.TokenType == JsonTokenType.Null)
        {
            return null;
        }
        if (reader.TokenType != JsonTokenType.StartArray)
        {
            throw ServiceException.TypeMismatch(path);
        }
        var definition = type.GetGenericTypeDefinition();
        var concrete = definition == typeof(HashSet<>) || definition == typeof(ISet<>)
            ? typeof(HashSet<>).MakeGenericType(elementType)
            : typeof(List<>).MakeGenericType(elementType);
        var collection = Activator.CreateInstance(concrete)!;
        var add = concrete.GetMethod("Add")!;
        // 元素类型本身可空（如 List<long?>）或字段标注了 KeepNullMembers：保留 null 成员，由接口按 Java 的结果处理
        var keepNull = keepNullMembers || Nullable.GetUnderlyingType(elementType) is not null;
        var nullable = keepNull || !elementType.IsValueType ? elementType : typeof(Nullable<>).MakeGenericType(elementType);
        var index = 0;
        while (true)
        {
            reader.Read();
            if (reader.TokenType == JsonTokenType.EndArray)
            {
                return collection;
            }
            var memberType = elementType.IsValueType ? nullable : elementType;
            var value = ReadValue(memberType, ref reader, $"{path}[{index}]", timeZone);
            if (value is null && !keepNull)
            {
                throw new InvalidOperationException($"集合字段 {path} 含 null 成员（.NET 不保存 null 成员）");
            }
            add.Invoke(collection, [value]);
            index++;
        }
    }

    private static bool IsIntegerLiteral(string number) => number.AsSpan().IndexOfAny(".eE") < 0;

    /// <summary>
    /// Jackson 默认 ACCEPT_FLOAT_AS_INT：整数字面量按原值；浮点先按 double 与目标边界比较（未截断的值越界即失败），再向零截断。
    /// Long 的上界按 double 是 2^63，等于它时与 Java <c>(long) d</c> 一样取 Long.MAX_VALUE。越界返回 null。
    /// </summary>
    internal static long? JsonNumberToInt(string number, int bits)
    {
        if (IsIntegerLiteral(number))
        {
            if (!long.TryParse(number, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value))
            {
                return null;
            }
            return bits == 32 && (value < int.MinValue || value > int.MaxValue) ? null : value;
        }
        var f = double.Parse(number, NumberStyles.Float, CultureInfo.InvariantCulture);
        if (bits == 32)
        {
            return f < int.MinValue || f > int.MaxValue ? null : (long)Math.Truncate(f);
        }
        const double upper = 9223372036854775808.0; // 2^63
        if (f < long.MinValue || f > upper || double.IsNaN(f))
        {
            return null;
        }
        return f == upper ? long.MaxValue : (long)Math.Truncate(f);
    }
}
