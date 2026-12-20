package properties

import (
	"slices"
	"unicode/utf16"
)

// ConcurrentHashMap 的常量（JDK 17）。
const (
	loadFactor          = 0.75
	treeifyThreshold    = 8
	untreeifyThreshold  = 6
	minTreeifyCapacity  = 64
	maximumCapacity     = 1 << 30
	hashBits            = 0x7fffffff
	defaultInitCapacity = 16
)

type node struct {
	hash  int32
	key   []uint16
	value []uint16
}

// bin 一个桶：链表或 TreeBin，nodes 是遍历顺序（链表的 next、TreeBin 的 first 链）。
type bin struct {
	tree  bool
	nodes []*node
}

// table 单线程使用的 ConcurrentHashMap：只模拟 put 与遍历顺序。
type table struct {
	bins    []*bin
	count   int
	sizeCtl int
}

// newTable ConcurrentHashMap(initialCapacity)：sizeCtl = tableSizeFor((long)(1.0 + initialCapacity / 0.75f))。
func newTable(initialCapacity int) *table {
	size := int64(1.0 + float64(float32(initialCapacity)/float32(loadFactor)))
	capacity := maximumCapacity
	if size < maximumCapacity {
		capacity = tableSizeFor(int(size))
	}
	return &table{sizeCtl: capacity}
}

func tableSizeFor(c int) int {
	n := 1
	for n < c {
		n <<= 1
	}
	return min(n, maximumCapacity)
}

// hashCode String#hashCode。
func hashCode(units []uint16) int32 {
	var h int32
	for _, c := range units {
		h = 31*h + int32(c)
	}
	return h
}

// spread ConcurrentHashMap#spread。
func spread(h int32) int32 {
	return (h ^ int32(uint32(h)>>16)) & hashBits
}

// put ConcurrentHashMap#putVal（onlyIfAbsent=false）。
func (t *table) put(key, value []uint16) {
	h := spread(hashCode(key))
	if t.bins == nil {
		t.initTable()
	}
	i := (len(t.bins) - 1) & int(h)
	b := t.bins[i]
	binCount := 0
	switch {
	case b == nil:
		t.bins[i] = &bin{nodes: []*node{{hash: h, key: key, value: value}}}
	case !b.tree:
		// binCount 是遍历到的节点个数：命中第 j 个为 j+1，追加到长度 L 的链表末尾为 L
		binCount = len(b.nodes)
		replaced := false
		for j, n := range b.nodes {
			if n.hash == h && slices.Equal(n.key, key) {
				n.value, binCount, replaced = value, j+1, true
				break
			}
		}
		if !replaced {
			b.nodes = append(b.nodes, &node{hash: h, key: key, value: value})
		}
		if binCount >= treeifyThreshold {
			t.treeifyBin(i)
		}
		if replaced {
			return
		}
	default:
		// TreeBin#putTreeVal：已有的键原地替换；新节点放在 first 链的最前面
		binCount = 2
		for _, n := range b.nodes {
			if n.hash == h && slices.Equal(n.key, key) {
				n.value = value
				return
			}
		}
		b.nodes = append([]*node{{hash: h, key: key, value: value}}, b.nodes...)
	}
	t.addCount(binCount)
}

func (t *table) initTable() {
	n := defaultInitCapacity
	if t.sizeCtl > 0 {
		n = t.sizeCtl
	}
	t.bins = make([]*bin, n)
	t.sizeCtl = n - n>>2
}

// addCount 计数加一后，元素数达到 sizeCtl 时扩容，直到低于阈值。
func (t *table) addCount(check int) {
	t.count++
	if check < 0 {
		return
	}
	for t.count >= t.sizeCtl && len(t.bins) < maximumCapacity {
		t.transfer()
	}
}

// treeifyBin 表长不足 64 时改为 tryPresize(n << 1)，否则把链表换成 TreeBin（顺序不变）。
func (t *table) treeifyBin(index int) {
	n := len(t.bins)
	if n < minTreeifyCapacity {
		t.tryPresize(n << 1)
		return
	}
	if b := t.bins[index]; b != nil && !b.tree {
		b.tree = true
	}
}

func (t *table) tryPresize(size int) {
	c := maximumCapacity
	if size < maximumCapacity>>1 {
		c = tableSizeFor(size + size>>1 + 1)
	}
	for {
		if c <= t.sizeCtl || len(t.bins) >= maximumCapacity {
			return
		}
		t.transfer()
	}
}

// transfer 扩容到两倍：链表按 lastRun 拆分（lastRun 起的尾段保持原序，之前的节点逐个头插，顺序反转）；
// TreeBin 按原序拆成高低两段，不超过 6 个节点时退回链表。
func (t *table) transfer() {
	n := len(t.bins)
	next := make([]*bin, n<<1)
	for i, b := range t.bins {
		if b == nil {
			continue
		}
		var lo, hi []*node
		if b.tree {
			for _, x := range b.nodes {
				if int(x.hash)&n == 0 {
					lo = append(lo, x)
				} else {
					hi = append(hi, x)
				}
			}
			next[i] = newBin(lo, len(lo) > untreeifyThreshold)
			next[i+n] = newBin(hi, len(hi) > untreeifyThreshold)
			continue
		}
		runBit, lastRun := int(b.nodes[0].hash)&n, 0
		for j := 1; j < len(b.nodes); j++ {
			if bit := int(b.nodes[j].hash) & n; bit != runBit {
				runBit, lastRun = bit, j
			}
		}
		if runBit == 0 {
			lo = slices.Clone(b.nodes[lastRun:])
		} else {
			hi = slices.Clone(b.nodes[lastRun:])
		}
		for j := 0; j < lastRun; j++ {
			x := b.nodes[j]
			if int(x.hash)&n == 0 {
				lo = append([]*node{x}, lo...)
			} else {
				hi = append([]*node{x}, hi...)
			}
		}
		next[i] = newBin(lo, false)
		next[i+n] = newBin(hi, false)
	}
	t.bins = next
	t.sizeCtl = n<<1 - n>>1
}

func newBin(nodes []*node, tree bool) *bin {
	if len(nodes) == 0 {
		return nil
	}
	return &bin{tree: tree, nodes: nodes}
}

// entries 按 Traverser 的顺序：桶下标从小到大，桶内按 next 链。
func (t *table) entries() []Entry {
	result := make([]Entry, 0, t.count)
	for _, b := range t.bins {
		if b == nil {
			continue
		}
		for _, n := range b.nodes {
			result = append(result, Entry{Key: string(utf16.Decode(n.key)), Value: string(utf16.Decode(n.value))})
		}
	}
	return result
}
