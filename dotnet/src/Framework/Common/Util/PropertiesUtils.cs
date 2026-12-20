namespace Yudao.Framework.Common.Util;

/// <summary>
/// JDK 17 <c>java.util.Properties</c> 的 <c>load(Reader)</c> 与遍历顺序（移植自 Go <c>framework/javaprops</c>）。
/// Spring Data Redis 把 INFO 的文本按 Properties#load 解析（Converters#toProperties），Jackson 序列化 Properties 与
/// RedisConvert 的 forEach 都按底层 ConcurrentHashMap(8) 的遍历顺序。这里移植 Properties.LineReader、loadConvert 与 load0，
/// 再按单线程 put 模拟 ConcurrentHashMap 的建表、扩容（transfer 的 lastRun 拆分）、树化（treeifyBin、tryPresize）与 TreeBin
/// 的插入，得到同样的遍历顺序。对照由单测 <c>PropertiesUtilsTests</c> 与 Go 同一份 JDK 17 探针结果保证。文本按 UTF-16 码元处理，
/// 与 Java char 一致。
/// </summary>
public static class PropertiesUtils
{
    /// <summary>\uXXXX 不完整或含非十六进制字符（Java IllegalArgumentException("Malformed \\uxxxx encoding.")）。</summary>
    public const string MalformedUnicode = "Malformed \\uxxxx encoding.";

    /// <summary>
    /// 按 Properties#load 解析，返回按 Properties 遍历顺序排列的键值（同一个键后写的值覆盖、位置不变）。
    /// \uXXXX 写错时抛 <see cref="FormatException"/>（消息为 <see cref="MalformedUnicode"/>）。
    /// </summary>
    public static List<KeyValuePair<string, string>> Load(string text)
    {
        var reader = new LineReader(text);
        var table = new ConcurrentHashMapOrder(8);
        while (reader.ReadLine() is { } line)
        {
            var (key, value) = SplitLine(line);
            table.Put(key, value);
        }
        return table.Entries();
    }

    /// <summary>Properties#load0：键在第一个未转义的 <c>=</c>、<c>:</c> 或空白处结束；值跳过分隔符两侧的空白（最多再吃一个 <c>=</c> 或 <c>:</c>）。</summary>
    private static (string Key, string Value) SplitLine(string line)
    {
        var limit = line.Length;
        var keyLen = 0;
        var valueStart = limit;
        var hasSep = false;
        var precedingBackslash = false;
        while (keyLen < limit)
        {
            var c = line[keyLen];
            if ((c == '=' || c == ':') && !precedingBackslash)
            {
                valueStart = keyLen + 1;
                hasSep = true;
                break;
            }
            if ((c == ' ' || c == '\t' || c == '\f') && !precedingBackslash)
            {
                valueStart = keyLen + 1;
                break;
            }
            precedingBackslash = c == '\\' && !precedingBackslash;
            keyLen++;
        }
        while (valueStart < limit)
        {
            var c = line[valueStart];
            if (c != ' ' && c != '\t' && c != '\f')
            {
                if (!hasSep && (c == '=' || c == ':'))
                {
                    hasSep = true;
                }
                else
                {
                    break;
                }
            }
            valueStart++;
        }
        return (LoadConvert(line, 0, keyLen), LoadConvert(line, valueStart, limit - valueStart));
    }

    /// <summary>Properties#loadConvert：处理 \uXXXX、\t、\r、\n、\f，其它 <c>\x</c> 得到 x。</summary>
    private static string LoadConvert(string input, int off, int length)
    {
        var end = off + length;
        var output = new System.Text.StringBuilder(length);
        while (off < end)
        {
            var c = input[off++];
            if (c != '\\')
            {
                output.Append(c);
                continue;
            }
            // 反斜杠不会是区间的最后一个字符（ReadLine 去掉了行尾的单个反斜杠，键在未转义的分隔符处结束）
            c = input[off++];
            if (c == 'u')
            {
                if (off > end - 4)
                {
                    throw new FormatException(MalformedUnicode);
                }
                var value = 0;
                for (var i = 0; i < 4; i++)
                {
                    c = input[off++];
                    value = c switch
                    {
                        >= '0' and <= '9' => (value << 4) + c - '0',
                        >= 'a' and <= 'f' => (value << 4) + 10 + c - 'a',
                        >= 'A' and <= 'F' => (value << 4) + 10 + c - 'A',
                        _ => throw new FormatException(MalformedUnicode),
                    };
                }
                output.Append((char)value);
                continue;
            }
            output.Append(c switch
            {
                't' => '\t',
                'r' => '\r',
                'n' => '\n',
                'f' => '\f',
                _ => c,
            });
        }
        return output.ToString();
    }

    /// <summary>Properties.LineReader：读出一个逻辑行（跳过注释与空行、合并续行、去掉行首空白）。</summary>
    private sealed class LineReader(string input)
    {
        private int _off;

        /// <summary>null 对应 Java 返回 -1。</summary>
        public string? ReadLine()
        {
            var buf = new System.Text.StringBuilder();
            bool skipWhiteSpace = true, appendedLineBegin = false, precedingBackslash = false;
            while (true)
            {
                if (_off >= input.Length)
                {
                    if (buf.Length == 0)
                    {
                        return null;
                    }
                    if (precedingBackslash)
                    {
                        buf.Length--;
                    }
                    return buf.ToString();
                }
                var c = input[_off++];
                if (skipWhiteSpace)
                {
                    if (c == ' ' || c == '\t' || c == '\f')
                    {
                        continue;
                    }
                    if (!appendedLineBegin && (c == '\r' || c == '\n'))
                    {
                        continue;
                    }
                    skipWhiteSpace = false;
                    appendedLineBegin = false;
                }
                if (buf.Length == 0 && (c == '#' || c == '!'))
                {
                    // 注释读到行尾；文本在注释里结束时返回 -1
                    while (true)
                    {
                        if (_off >= input.Length)
                        {
                            return null;
                        }
                        c = input[_off++];
                        if (c == '\r' || c == '\n')
                        {
                            break;
                        }
                    }
                    skipWhiteSpace = true;
                    continue;
                }
                if (c != '\n' && c != '\r')
                {
                    buf.Append(c);
                    precedingBackslash = c == '\\' && !precedingBackslash;
                    continue;
                }
                if (buf.Length == 0)
                {
                    skipWhiteSpace = true;
                    continue;
                }
                if (_off >= input.Length)
                {
                    if (precedingBackslash)
                    {
                        buf.Length--;
                    }
                    return buf.ToString();
                }
                if (!precedingBackslash)
                {
                    return buf.ToString();
                }
                // 续行：去掉行尾的反斜杠，跳过下一行的行首空白；\r\n 当作一个换行
                buf.Length--;
                skipWhiteSpace = true;
                appendedLineBegin = true;
                precedingBackslash = false;
                if (c == '\r' && input[_off] == '\n')
                {
                    _off++;
                }
            }
        }
    }
}

/// <summary>
/// 单线程使用的 ConcurrentHashMap（JDK 17）：只模拟 put 与遍历顺序。
/// </summary>
internal sealed class ConcurrentHashMapOrder
{
    private const int TreeifyThreshold = 8;
    private const int UntreeifyThreshold = 6;
    private const int MinTreeifyCapacity = 64;
    private const int MaximumCapacity = 1 << 30;
    private const int HashBits = 0x7fffffff;
    private const int DefaultInitCapacity = 16;

    private Bin?[]? _bins;
    private int _count;
    private int _sizeCtl;

    /// <summary>ConcurrentHashMap(initialCapacity)：sizeCtl = tableSizeFor((long)(1.0 + initialCapacity / 0.75f))。</summary>
    public ConcurrentHashMapOrder(int initialCapacity)
    {
        var size = (long)(1.0 + (double)(initialCapacity / 0.75f));
        _sizeCtl = size >= MaximumCapacity ? MaximumCapacity : TableSizeFor((int)size);
    }

    internal int Length => _bins?.Length ?? 0;

    internal int SizeCtl => _sizeCtl;

    internal int Count => _count;

    /// <summary>桶内节点的键（遍历顺序）与是否为 TreeBin，供单测检查。</summary>
    internal (bool Tree, List<string> Keys)? BinAt(int index) =>
        _bins?[index] is { } bin ? (bin.Tree, bin.Nodes.Select(node => node.Key).ToList()) : null;

    private sealed class Node(int hash, string key, string value)
    {
        public int Hash { get; } = hash;

        public string Key { get; } = key;

        public string Value { get; set; } = value;
    }

    /// <summary>一个桶：链表或 TreeBin，Nodes 是遍历顺序（链表的 next、TreeBin 的 first 链）。</summary>
    private sealed class Bin(bool tree, List<Node> nodes)
    {
        public bool Tree { get; set; } = tree;

        public List<Node> Nodes { get; set; } = nodes;
    }

    private static int TableSizeFor(int c)
    {
        var n = 1;
        while (n < c)
        {
            n <<= 1;
        }
        return Math.Min(n, MaximumCapacity);
    }

    /// <summary>String#hashCode。</summary>
    private static int HashCode(string text)
    {
        var h = 0;
        foreach (var c in text)
        {
            h = unchecked((31 * h) + c);
        }
        return h;
    }

    /// <summary>ConcurrentHashMap#spread。</summary>
    internal static int Spread(string key)
    {
        var h = HashCode(key);
        return (h ^ (int)((uint)h >> 16)) & HashBits;
    }

    /// <summary>ConcurrentHashMap#putVal（onlyIfAbsent=false）。</summary>
    public void Put(string key, string value)
    {
        var h = Spread(key);
        if (_bins is null)
        {
            InitTable();
        }
        var i = (_bins!.Length - 1) & h;
        var bin = _bins[i];
        int binCount;
        if (bin is null)
        {
            _bins[i] = new Bin(false, [new Node(h, key, value)]);
            binCount = 0;
        }
        else if (!bin.Tree)
        {
            // binCount 是遍历到的节点个数：命中第 j 个为 j+1，追加到长度 L 的链表末尾为 L
            binCount = bin.Nodes.Count;
            var replaced = false;
            for (var j = 0; j < bin.Nodes.Count; j++)
            {
                var node = bin.Nodes[j];
                if (node.Hash == h && node.Key == key)
                {
                    node.Value = value;
                    binCount = j + 1;
                    replaced = true;
                    break;
                }
            }
            if (!replaced)
            {
                bin.Nodes.Add(new Node(h, key, value));
            }
            if (binCount >= TreeifyThreshold)
            {
                TreeifyBin(i);
            }
            if (replaced)
            {
                return;
            }
        }
        else
        {
            // TreeBin#putTreeVal：已有的键原地替换；新节点放在 first 链的最前面
            binCount = 2;
            foreach (var node in bin.Nodes)
            {
                if (node.Hash == h && node.Key == key)
                {
                    node.Value = value;
                    return;
                }
            }
            bin.Nodes.Insert(0, new Node(h, key, value));
        }
        AddCount(binCount);
    }

    private void InitTable()
    {
        var n = _sizeCtl > 0 ? _sizeCtl : DefaultInitCapacity;
        _bins = new Bin?[n];
        _sizeCtl = n - (n >> 2);
    }

    /// <summary>计数加一后，元素数达到 sizeCtl 时扩容，直到低于阈值。</summary>
    private void AddCount(int check)
    {
        _count++;
        if (check < 0)
        {
            return;
        }
        while (_count >= _sizeCtl && _bins!.Length < MaximumCapacity)
        {
            Transfer();
        }
    }

    /// <summary>表长不足 64 时改为 tryPresize(n &lt;&lt; 1)，否则把链表换成 TreeBin（顺序不变）。</summary>
    private void TreeifyBin(int index)
    {
        var n = _bins!.Length;
        if (n < MinTreeifyCapacity)
        {
            TryPresize(n << 1);
            return;
        }
        if (_bins[index] is { Tree: false } bin)
        {
            bin.Tree = true;
        }
    }

    private void TryPresize(int size)
    {
        var c = size >= MaximumCapacity >> 1 ? MaximumCapacity : TableSizeFor(size + (size >> 1) + 1);
        while (c > _sizeCtl && _bins!.Length < MaximumCapacity)
        {
            Transfer();
        }
    }

    /// <summary>
    /// 扩容到两倍：链表按 lastRun 拆分（lastRun 起的尾段保持原序，之前的节点逐个头插，顺序反转）；TreeBin 按原序拆成高低两段，
    /// 不超过 6 个节点时退回链表。
    /// </summary>
    private void Transfer()
    {
        var bins = _bins!;
        var n = bins.Length;
        var next = new Bin?[n << 1];
        for (var i = 0; i < n; i++)
        {
            var bin = bins[i];
            if (bin is null)
            {
                continue;
            }
            List<Node> lo = [];
            List<Node> hi = [];
            if (bin.Tree)
            {
                foreach (var x in bin.Nodes)
                {
                    ((x.Hash & n) == 0 ? lo : hi).Add(x);
                }
                next[i] = NewBin(lo, lo.Count > UntreeifyThreshold);
                next[i + n] = NewBin(hi, hi.Count > UntreeifyThreshold);
                continue;
            }
            var runBit = bin.Nodes[0].Hash & n;
            var lastRun = 0;
            for (var j = 1; j < bin.Nodes.Count; j++)
            {
                var bit = bin.Nodes[j].Hash & n;
                if (bit != runBit)
                {
                    runBit = bit;
                    lastRun = j;
                }
            }
            (runBit == 0 ? lo : hi).AddRange(bin.Nodes.Skip(lastRun));
            for (var j = 0; j < lastRun; j++)
            {
                var x = bin.Nodes[j];
                ((x.Hash & n) == 0 ? lo : hi).Insert(0, x);
            }
            next[i] = NewBin(lo, false);
            next[i + n] = NewBin(hi, false);
        }
        _bins = next;
        _sizeCtl = (n << 1) - (n >> 1);
    }

    private static Bin? NewBin(List<Node> nodes, bool tree) => nodes.Count == 0 ? null : new Bin(tree, nodes);

    /// <summary>按 Traverser 的顺序：桶下标从小到大，桶内按 next 链。</summary>
    public List<KeyValuePair<string, string>> Entries()
    {
        var result = new List<KeyValuePair<string, string>>(_count);
        foreach (var bin in _bins ?? [])
        {
            if (bin is null)
            {
                continue;
            }
            result.AddRange(bin.Nodes.Select(node => new KeyValuePair<string, string>(node.Key, node.Value)));
        }
        return result;
    }
}
