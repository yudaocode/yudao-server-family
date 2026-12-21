namespace Yudao.Module.System.Job;

/// <summary>
/// <c>new ConcurrentHashMap&lt;Long, ?&gt;()</c> 单线程依次 put 若干个互不相同的键后 keySet 的遍历顺序（JDK 17）。
/// 按 JDK 17 源码模拟：链表尾部追加；放入后链表原有节点数达到 8 且表长不足 64 时 <c>tryPresize(n &lt;&lt; 1)</c>，表长已到 64 时转为树
/// （first 链保持原顺序，之后新节点放在 first 链头部）；元素个数达到 sizeCtl 时 transfer：从高位桶到低位桶，每个桶找出 lastRun 原样搬走，
/// 其余节点逐个插到对应新链表的头部；树桶按 first 链顺序拆分。遍历按桶下标升序，桶内按链表（树桶按 first 链）顺序。
/// 与 Go <c>internal/system/job/chm.go</c> 同一份实现，对照同一份 JDK 17 实跑样本。
/// </summary>
internal static class ConcurrentHashMapOrder
{
    private const int TreeifyThreshold = 8;
    private const int UntreeifyThreshold = 6;
    private const int MinTreeifyCapacity = 64;
    private const int MaxCapacity = 1 << 30;

    /// <summary>按给定的放入顺序（编号升序）返回遍历顺序。</summary>
    internal static List<long> KeyOrder(IEnumerable<long> keys)
    {
        var map = new Map();
        foreach (var key in keys)
        {
            map.Put(key);
        }
        return [.. map.Table.SelectMany(bin => bin.Nodes).Select(node => node.Key)];
    }

    /// <summary>Long#hashCode 后 <c>(h ^ (h &gt;&gt;&gt; 16)) &amp; HASH_BITS</c>。</summary>
    internal static int Spread(long key)
    {
        var h = (int)((ulong)key ^ ((ulong)key >> 32));
        return (h ^ (int)((uint)h >> 16)) & 0x7fffffff;
    }

    /// <summary>不小于 <paramref name="c"/> 的 2 的幂。</summary>
    private static int TableSizeFor(int c)
    {
        var n = 1;
        while (n < c && n < MaxCapacity)
        {
            n <<= 1;
        }
        return n;
    }

    private readonly record struct Node(int Hash, long Key);

    private sealed class Bin
    {
        public List<Node> Nodes { get; set; } = [];

        public bool Tree { get; set; }
    }

    private sealed class Map
    {
        private int _sizeCtl;
        private int _count;

        public Bin[] Table { get; private set; } = [];

        public void Put(long key)
        {
            if (Table.Length == 0)
            {
                Table = NewTable(16); // initTable：DEFAULT_CAPACITY
                _sizeCtl = 12;
            }
            var hash = Spread(key);
            var n = Table.Length;
            var index = hash & (n - 1);
            var bin = Table[index];
            var binCount = 0;
            if (bin.Nodes.Count == 0)
            {
                bin.Nodes = [new Node(hash, key)];
            }
            else if (bin.Tree)
            {
                bin.Nodes.Insert(0, new Node(hash, key)); // putTreeVal：新节点成为 first
                binCount = 2;
            }
            else
            {
                binCount = bin.Nodes.Count;
                bin.Nodes.Add(new Node(hash, key));
            }
            if (binCount >= TreeifyThreshold)
            {
                TreeifyBin(index);
            }
            AddCount();
        }

        private void TreeifyBin(int index)
        {
            var n = Table.Length;
            if (n < MinTreeifyCapacity)
            {
                TryPresize(n << 1);
                return;
            }
            Table[index].Tree = true; // TreeBin(hd)：first 链保持链表顺序
        }

        private void TryPresize(int size)
        {
            var c = size >= (MaxCapacity >> 1) ? MaxCapacity : TableSizeFor(size + (size >> 1) + 1);
            while (_sizeCtl >= 0)
            {
                if (c <= _sizeCtl || Table.Length >= MaxCapacity)
                {
                    break;
                }
                Transfer();
            }
        }

        private void AddCount()
        {
            _count++;
            while (_count >= _sizeCtl && Table.Length < MaxCapacity)
            {
                Transfer();
            }
        }

        private void Transfer()
        {
            var n = Table.Length;
            var next = NewTable(n << 1);
            for (var i = n - 1; i >= 0; i--)
            {
                var bin = Table[i];
                if (bin.Nodes.Count == 0)
                {
                    continue;
                }
                List<Node> lo = [];
                List<Node> hi = [];
                if (bin.Tree)
                {
                    foreach (var node in bin.Nodes)
                    {
                        (((node.Hash & n) == 0) ? lo : hi).Add(node);
                    }
                    next[i] = new Bin { Nodes = lo, Tree = lo.Count > UntreeifyThreshold };
                    next[i + n] = new Bin { Nodes = hi, Tree = hi.Count > UntreeifyThreshold };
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
                    var node = bin.Nodes[j];
                    ((node.Hash & n) == 0 ? lo : hi).Insert(0, node);
                }
                next[i] = new Bin { Nodes = lo };
                next[i + n] = new Bin { Nodes = hi };
            }
            Table = next;
            _sizeCtl = (n << 1) - (n >> 1);
        }

        private static Bin[] NewTable(int length)
        {
            var table = new Bin[length];
            for (var i = 0; i < length; i++)
            {
                table[i] = new Bin();
            }
            return table;
        }
    }
}
