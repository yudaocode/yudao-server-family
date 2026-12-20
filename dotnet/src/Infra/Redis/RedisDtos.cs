using System.Text.Json;
using System.Text.Json.Serialization;

namespace Yudao.Module.Infra.Redis;

public sealed class RedisMonitorRespVO
{
    public RedisProperties Info { get; init; } = new([]);

    public long DbSize { get; init; }

    public List<CommandStat> CommandStats { get; init; } = [];

    public sealed class CommandStat
    {
        public string Command { get; init; } = "";

        public long Calls { get; init; }

        public long Usec { get; init; }
    }
}

/// <summary>
/// java.util.Properties：键值都是字符串，按 Properties 的遍历顺序写成 JSON 对象（键原样，不套命名策略）。
/// </summary>
[JsonConverter(typeof(RedisPropertiesConverter))]
public sealed class RedisProperties(IReadOnlyList<KeyValuePair<string, string>> entries)
{
    public IReadOnlyList<KeyValuePair<string, string>> Entries { get; } = entries;
}

public sealed class RedisPropertiesConverter : JsonConverter<RedisProperties>
{
    public override RedisProperties Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        throw new NotSupportedException("RedisProperties 只用于响应");

    public override void Write(Utf8JsonWriter writer, RedisProperties value, JsonSerializerOptions options)
    {
        writer.WriteStartObject();
        foreach (var (key, text) in value.Entries)
        {
            writer.WriteString(key, text);
        }
        writer.WriteEndObject();
    }
}
