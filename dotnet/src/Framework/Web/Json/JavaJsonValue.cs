using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Yudao.Framework.ApiLog;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// 一个 JSON 值在 Java 侧对应的对象类型（Jackson 2.21.4 UntypedObjectDeserializer 读成 <c>Object</c> 时的结果）。
/// 成员名照 Java 类型取，所以关掉 CA1720。
/// </summary>
#pragma warning disable CA1720
public enum JavaJsonKind
{
    Null,
    Bool,
    String,

    /// <summary>java.lang.Integer。</summary>
    Int,

    /// <summary>java.lang.Long。</summary>
    Long,

    /// <summary>java.math.BigInteger。</summary>
    BigInt,

    /// <summary>java.lang.Double。</summary>
    Double,

    /// <summary>java.util.LinkedHashMap。</summary>
    Object,

    /// <summary>java.util.ArrayList。</summary>
    Array,
}
#pragma warning restore CA1720

/// <summary>
/// 按 Java 侧的类型模型处理任意 JSON 值，对应 Jackson 2.21.4 把 JSON 读成 <c>Map&lt;String, Object&gt;</c>、yudao 的
/// ObjectMapper 再写回 JSON，以及这些对象的 <c>Object#toString</c>（规则与用例取自 Go <c>framework/javajson</c>，Go 已对照
/// Jackson、hutool 实跑）：
/// <list type="bullet">
/// <item>读取：对象是 LinkedHashMap（重复的键保留第一次出现的位置、取最后的值），数组是 ArrayList；整数按大小为 Integer、Long 或
/// BigInteger（-0 为 0），带小数点或指数的为 Double（溢出为 ±Infinity）。上限同 Jackson StreamReadConstraints：嵌套 1000 层、
/// 数字 1000 位、属性名 50000 个 UTF-8 字节、字符串 20,000,000 个 UTF-16 码元，超出按系统异常。</item>
/// <item>写出（<see cref="ToJson"/>）：Long 不在 (-2^53+1, 2^53-1) 开区间内时写成字符串（yudao NumberSerializer），Integer、
/// BigInteger 照写数字；Double 按 Java Double#toString，非有限值写成字符串；字符串按 Jackson 的转义。</item>
/// <item>toString（<see cref="ToJavaString"/>）：String 原样，数字与布尔按 Java 文本，Map 为 <c>{k=v, k2=v2}</c>，List 为
/// <c>[a, b]</c>，嵌套的 null 为 <c>null</c>。</item>
/// </list>
/// 作为响应字段时按 <see cref="ToJson"/> 原样写出。
/// </summary>
[JsonConverter(typeof(JavaJsonValueConverter))]
public sealed class JavaJsonValue
{
    /// <summary>Jackson StreamReadConstraints 的默认上限。</summary>
    public const int MaxDepth = 1000;

    private const int MaxNumberLength = 1000;
    private const int MaxNameBytes = 50_000;
    private const int MaxStringLength = 20_000_000;

    public static readonly JavaJsonValue Null = new(JavaJsonKind.Null);

    private readonly bool _bool;
    private readonly string _text = "";
    private readonly long _long;
    private readonly double _double;
    private readonly List<string> _keys = [];
    private readonly List<JavaJsonValue> _items = [];

    private JavaJsonValue(JavaJsonKind kind) => Kind = kind;

    private JavaJsonValue(JavaJsonKind kind, string text, long longValue = 0, double doubleValue = 0, bool boolValue = false)
    {
        Kind = kind;
        _text = text;
        _long = longValue;
        _double = doubleValue;
        _bool = boolValue;
    }

    public JavaJsonKind Kind { get; }

    public bool IsNull => Kind == JavaJsonKind.Null;

    /// <summary>对象的键，按 LinkedHashMap 的顺序。</summary>
    public IReadOnlyList<string> Keys => _keys;

    /// <summary>对象或数组的成员。</summary>
    public IReadOnlyList<JavaJsonValue> Items => _items;

    /// <summary>String 的内容；不是 String 时为 null。</summary>
    public string? Text => Kind == JavaJsonKind.String ? _text : null;

    /// <summary>数字在输入里的原文（Jackson <c>getValueAsString</c> 对数字取输入文本）；不是数字时为 null。</summary>
    public string? NumberText => Kind is JavaJsonKind.Int or JavaJsonKind.Long or JavaJsonKind.BigInt or JavaJsonKind.Double ? _text : null;

    /// <summary>布尔值；不是布尔时为 null。</summary>
    public bool? Bool => Kind == JavaJsonKind.Bool ? _bool : null;

    /// <summary>java.lang.String 值。</summary>
    public static JavaJsonValue OfString(string text) => new(JavaJsonKind.String, text);

    /// <summary>
    /// 把对象里已有键 key 的值换成 value 的副本（Map#put 已有键，位置不变）；不是对象或没有该键时返回自身。
    /// </summary>
    public JavaJsonValue With(string key, JavaJsonValue value)
    {
        var index = Kind == JavaJsonKind.Object ? _keys.IndexOf(key) : -1;
        if (index < 0)
        {
            return this;
        }
        var copy = new JavaJsonValue(JavaJsonKind.Object);
        copy._keys.AddRange(_keys);
        copy._items.AddRange(_items);
        copy._items[index] = value;
        return copy;
    }

    /// <summary>Map#get：不是对象或没有该键时返回 <see cref="Null"/>。</summary>
    public JavaJsonValue Get(string key)
    {
        if (Kind != JavaJsonKind.Object)
        {
            return Null;
        }
        var index = _keys.IndexOf(key);
        return index < 0 ? Null : _items[index];
    }

    /// <summary>
    /// 请求体里已经由 <see cref="Utf8JsonReader"/>（MaxDepth 为 <see cref="MaxDepth"/>）读出的值。
    /// </summary>
    public static JavaJsonValue FromElement(JsonElement element)
    {
        switch (element.ValueKind)
        {
            case JsonValueKind.Null:
                return Null;
            case JsonValueKind.True:
                return new JavaJsonValue(JavaJsonKind.Bool, "", boolValue: true);
            case JsonValueKind.False:
                return new JavaJsonValue(JavaJsonKind.Bool, "", boolValue: false);
            case JsonValueKind.String:
                var text = element.GetString()!;
                if (text.Length > MaxStringLength)
                {
                    throw new InvalidOperationException("JSON 字符串超出 Jackson 的读取上限");
                }
                return new JavaJsonValue(JavaJsonKind.String, text);
            case JsonValueKind.Number:
                return ParseNumber(element.GetRawText());
            case JsonValueKind.Array:
                var array = new JavaJsonValue(JavaJsonKind.Array);
                foreach (var item in element.EnumerateArray())
                {
                    array._items.Add(FromElement(item));
                }
                return array;
            case JsonValueKind.Object:
                var map = new JavaJsonValue(JavaJsonKind.Object);
                var index = new Dictionary<string, int>(StringComparer.Ordinal);
                foreach (var property in element.EnumerateObject())
                {
                    var name = property.Name;
                    if (Encoding.UTF8.GetByteCount(name) > MaxNameBytes)
                    {
                        throw new InvalidOperationException("JSON 属性名超出 Jackson 的读取上限");
                    }
                    var value = FromElement(property.Value);
                    // LinkedHashMap#put：已有的键位置不变、值替换
                    if (index.TryGetValue(name, out var at))
                    {
                        map._items[at] = value;
                    }
                    else
                    {
                        index[name] = map._keys.Count;
                        map._keys.Add(name);
                        map._items.Add(value);
                    }
                }
                return map;
            default:
                throw new InvalidOperationException($"不支持的 JSON 值类型 {element.ValueKind}");
        }
    }

    /// <summary>
    /// 读取库里的 JSON 文本（ObjectMapper#readValue(String)，没有开启 FAIL_ON_TRAILING_TOKENS）：只读第一个根值，其后的文本
    /// 不再解析。语法错误或超出上限时抛异常（按系统异常）。
    /// </summary>
    public static JavaJsonValue ParseFirst(string text)
    {
        var bytes = Encoding.UTF8.GetBytes(text);
        var reader = new Utf8JsonReader(bytes, new JsonReaderOptions
        {
            CommentHandling = JsonCommentHandling.Disallow,
            MaxDepth = MaxDepth,
            AllowMultipleValues = true,
        });
        if (!reader.Read())
        {
            throw new JsonException("JSON 文本为空");
        }
        return FromElement(JsonElement.ParseValue(ref reader));
    }

    /// <summary>JsonParser#getNumberType：整数按能装下的最小类型（int、long、BigInteger），其余为 double。</summary>
    private static JavaJsonValue ParseNumber(string literal)
    {
        var digits = 0;
        foreach (var c in literal)
        {
            if (c is >= '0' and <= '9')
            {
                digits++;
            }
        }
        if (digits > MaxNumberLength)
        {
            throw new InvalidOperationException("JSON 数字超出 Jackson 的读取上限");
        }
        if (literal.AsSpan().IndexOfAny(".eE") < 0)
        {
            if (long.TryParse(literal, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value))
            {
                var kind = value is >= int.MinValue and <= int.MaxValue ? JavaJsonKind.Int : JavaJsonKind.Long;
                return new JavaJsonValue(kind, literal, longValue: value);
            }
            // JSON 整数字面量没有前导零与正号，原文即 BigInteger#toString
            _ = BigInteger.Parse(literal, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
            return new JavaJsonValue(JavaJsonKind.BigInt, literal);
        }
        var number = double.Parse(literal, NumberStyles.Float, CultureInfo.InvariantCulture);
        return new JavaJsonValue(JavaJsonKind.Double, literal, doubleValue: number);
    }

    /// <summary>yudao ObjectMapper 写出 <c>Map&lt;String, Object&gt;</c> 时的 JSON。</summary>
    public string ToJson()
    {
        var builder = new StringBuilder();
        WriteJson(builder);
        return builder.ToString();
    }

    private void WriteJson(StringBuilder builder)
    {
        switch (Kind)
        {
            case JavaJsonKind.Null:
                builder.Append("null");
                break;
            case JavaJsonKind.Bool:
                builder.Append(_bool ? "true" : "false");
                break;
            case JavaJsonKind.String:
                JavaJsonText.Write(builder, _text);
                break;
            case JavaJsonKind.Int:
                builder.Append(_long.ToString(CultureInfo.InvariantCulture));
                break;
            case JavaJsonKind.Long:
                var text = _long.ToString(CultureInfo.InvariantCulture);
                if (JsonWire.IsSafe(_long))
                {
                    builder.Append(text);
                }
                else
                {
                    JavaJsonText.Write(builder, text);
                }
                break;
            case JavaJsonKind.BigInt:
                builder.Append(_text);
                break;
            case JavaJsonKind.Double:
                var number = JavaJsonText.DoubleString(_double);
                if (double.IsFinite(_double))
                {
                    builder.Append(number);
                }
                else
                {
                    JavaJsonText.Write(builder, number);
                }
                break;
            case JavaJsonKind.Object:
                builder.Append('{');
                for (var i = 0; i < _keys.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(',');
                    }
                    JavaJsonText.Write(builder, _keys[i]);
                    builder.Append(':');
                    _items[i].WriteJson(builder);
                }
                builder.Append('}');
                break;
            case JavaJsonKind.Array:
                builder.Append('[');
                for (var i = 0; i < _items.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(',');
                    }
                    _items[i].WriteJson(builder);
                }
                builder.Append(']');
                break;
        }
    }

    /// <summary>Object#toString（String.valueOf）：null 为 "null"。</summary>
    public string ToJavaString()
    {
        var builder = new StringBuilder();
        WriteJava(builder);
        return builder.ToString();
    }

    private void WriteJava(StringBuilder builder)
    {
        switch (Kind)
        {
            case JavaJsonKind.Null:
                builder.Append("null");
                break;
            case JavaJsonKind.Bool:
                builder.Append(_bool ? "true" : "false");
                break;
            case JavaJsonKind.String:
                builder.Append(_text);
                break;
            case JavaJsonKind.Int or JavaJsonKind.Long:
                builder.Append(_long.ToString(CultureInfo.InvariantCulture));
                break;
            case JavaJsonKind.BigInt:
                builder.Append(_text);
                break;
            case JavaJsonKind.Double:
                builder.Append(JavaJsonText.DoubleString(_double));
                break;
            case JavaJsonKind.Object:
                // AbstractMap#toString
                builder.Append('{');
                for (var i = 0; i < _keys.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(", ");
                    }
                    builder.Append(_keys[i]).Append('=');
                    _items[i].WriteJava(builder);
                }
                builder.Append('}');
                break;
            case JavaJsonKind.Array:
                // AbstractCollection#toString
                builder.Append('[');
                for (var i = 0; i < _items.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(", ");
                    }
                    _items[i].WriteJava(builder);
                }
                builder.Append(']');
                break;
        }
    }
}

/// <summary>
/// <see cref="JavaJsonValue"/> 作为响应字段时原样写出 <see cref="JavaJsonValue.ToJson"/>。
/// </summary>
public sealed class JavaJsonValueConverter : JsonConverter<JavaJsonValue>
{
    public override bool HandleNull => false;

    public override JavaJsonValue Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        JavaJsonValue.FromElement(JsonElement.ParseValue(ref reader));

    public override void Write(Utf8JsonWriter writer, JavaJsonValue value, JsonSerializerOptions options) =>
        writer.WriteRawValue(value.ToJson(), skipInputValidation: true);
}
