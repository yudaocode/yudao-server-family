using System.Collections;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using Microsoft.AspNetCore.Http;

namespace Yudao.Framework.Protection;

/// <summary>
/// Key 生成的公共部分：MD5、方法参数拼接与本机节点标识。
/// </summary>
public static class ProtectionKeys
{
    /// <summary>参数的字符串化最多递归的层数，防止对象图含环时无限展开。</summary>
    private const int MaxDepth = 16;

    private static readonly Lazy<string> CurrentNodeValue = new(() => HostAddress() + "@" + Environment.ProcessId.ToString(CultureInfo.InvariantCulture));

    /// <summary>当前节点标识 <c>主机地址@进程号</c>（Java Hutool SystemUtil 的 hostInfo 地址加 PID）。</summary>
    public static string CurrentNode => CurrentNodeValue.Value;

    /// <summary>对应 Hutool <c>SecureUtil.md5</c>：UTF-8 字节的 MD5，小写十六进制。</summary>
    public static string Md5(string text)
    {
#pragma warning disable CA5351 // 与 Java 的 Key 一致，只用来缩短并打散 Key，不涉及安全
        var hash = MD5.HashData(Encoding.UTF8.GetBytes(text));
#pragma warning restore CA5351
        return Convert.ToHexStringLower(hash);
    }

    /// <summary>
    /// 对应 Java <c>StrUtils#joinMethodArgs</c>：用 <c>,</c> 连接各实参的字符串形式；null 为空串，请求、响应、上传文件、流这类参数为空串
    /// （Java 排除 javax/jakarta.servlet、org.springframework.web 包的类型）。同一参数每次得到同一个字符串，映射按字符串排序后拼接。
    /// </summary>
    public static string JoinArgs(IReadOnlyList<object?> args)
    {
        var parts = new string[args.Count];
        for (var i = 0; i < parts.Length; i++)
        {
            var arg = args[i];
            parts[i] = arg is null || IsExcluded(arg) ? "" : Stringify(arg, 0);
        }
        return string.Join(',', parts);
    }

    /// <summary>本机主机名解析出的第一个地址（Java <c>InetAddress.getLocalHost().getHostAddress()</c>），解析不了时为 127.0.0.1。</summary>
    public static string HostAddress()
    {
        try
        {
            var addresses = Dns.GetHostAddresses(Dns.GetHostName());
            return addresses.Length > 0 ? addresses[0].ToString() : "127.0.0.1";
        }
        catch (SocketException)
        {
            return "127.0.0.1";
        }
    }

    private static bool IsExcluded(object arg) =>
        arg is HttpContext or HttpRequest or HttpResponse or IFormFile or IFormFileCollection or IFormCollection or Stream or CancellationToken;

    private static string Stringify(object? value, int depth)
    {
        if (value is null)
        {
            return "null";
        }
        if (depth > MaxDepth)
        {
            return "...";
        }
        switch (value)
        {
            case string text:
                return text;
            case bool flag:
                return flag ? "true" : "false";
            case char ch:
                return new string(ch, 1);
            case DateTime dateTime:
                return dateTime.ToString("O", CultureInfo.InvariantCulture);
            case DateTimeOffset dateTimeOffset:
                return dateTimeOffset.ToString("O", CultureInfo.InvariantCulture);
            case IFormattable formattable:
                return formattable.ToString(null, CultureInfo.InvariantCulture);
            case IDictionary dictionary:
                return StringifyDictionary(dictionary, depth);
            case IEnumerable sequence:
                return StringifySequence(sequence, depth);
        }
        var type = value.GetType();
        var toString = type.GetMethod(nameof(ToString), Type.EmptyTypes);
        if (toString is not null && toString.DeclaringType != typeof(object) && toString.DeclaringType != typeof(ValueType))
        {
            return value.ToString() ?? "null";
        }
        return StringifyProperties(value, type, depth);
    }

    private static string StringifySequence(IEnumerable sequence, int depth)
    {
        var items = new List<string>();
        foreach (var item in sequence)
        {
            items.Add(Stringify(item, depth + 1));
        }
        return "[" + string.Join(", ", items) + "]";
    }

    private static string StringifyDictionary(IDictionary dictionary, int depth)
    {
        var items = new List<string>(dictionary.Count);
        foreach (DictionaryEntry entry in dictionary)
        {
            items.Add(Stringify(entry.Key, depth + 1) + "=" + Stringify(entry.Value, depth + 1));
        }
        // 映射无序：排序后拼接，同一映射每次得到同一个 Key
        items.Sort(StringComparer.Ordinal);
        return "{" + string.Join(", ", items) + "}";
    }

    private static string StringifyProperties(object value, Type type, int depth)
    {
        var properties = type.GetProperties(BindingFlags.Public | BindingFlags.Instance)
            .Where(property => property.CanRead && property.GetIndexParameters().Length == 0)
            .OrderBy(property => property.Name, StringComparer.Ordinal);
        var builder = new StringBuilder(type.Name).Append('{');
        var first = true;
        foreach (var property in properties)
        {
            if (!first)
            {
                builder.Append(", ");
            }
            first = false;
            builder.Append(property.Name).Append('=').Append(Stringify(property.GetValue(value), depth + 1));
        }
        return builder.Append('}').ToString();
    }
}
