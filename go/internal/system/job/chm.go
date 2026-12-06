package job

// concurrentHashMapOrder new ConcurrentHashMap<Long, ?>() 单线程依次 put keys（互不相同）后 keySet 的遍历顺序。
// 按 JDK 17 源码模拟：链表尾部追加；放入后链表原有节点数达到 8 且表长不足 64 时 tryPresize(n << 1)，表长已到 64
// 时转为树（first 链保持原顺序，之后新节点放在 first 链头部）；元素个数达到 sizeCtl 时 transfer：从高位桶到低位桶，
// 每个桶找出 lastRun 原样搬走，其余节点逐个插到对应新链表的头部；树桶按 first 链顺序拆分。
// 遍历按桶下标升序，桶内按链表（树桶按 first 链）顺序。
func concurrentHashMapOrder(keys []int64) []int64 {
	m := newCHM()
	for _, key := range keys {
		m.put(key)
	}
	out := make([]int64, 0, len(keys))
	for _, bin := range m.table {
		for _, node := range bin.nodes {
			out = append(out, node.key)
		}
	}
	return out
}

const (
	chmTreeifyThreshold   = 8
	chmUntreeifyThreshold = 6
	chmMinTreeifyCapacity = 64
	chmMaxCapacity        = 1 << 30
)

type chmNode struct {
	hash int32
	key  int64
}

type chmBin struct {
	nodes []chmNode
	tree  bool
}

type chm struct {
	table   []chmBin
	sizeCtl int
	count   int
}

func newCHM() *chm { return &chm{} }

// spread Long#hashCode 后 (h ^ (h >>> 16)) & HASH_BITS。
func chmSpread(key int64) int32 {
	h := int32(uint64(key) ^ uint64(key)>>32)
	return (h ^ int32(uint32(h)>>16)) & 0x7fffffff
}

func (m *chm) put(key int64) {
	if m.table == nil {
		m.table = make([]chmBin, 16) // initTable：DEFAULT_CAPACITY
		m.sizeCtl = 12
	}
	hash := chmSpread(key)
	n := len(m.table)
	bin := &m.table[int(hash)&(n-1)]
	binCount := 0
	switch {
	case len(bin.nodes) == 0:
		bin.nodes = []chmNode{{hash, key}}
	case bin.tree:
		bin.nodes = append([]chmNode{{hash, key}}, bin.nodes...) // putTreeVal：新节点成为 first
		binCount = 2
	default:
		binCount = len(bin.nodes)
		bin.nodes = append(bin.nodes, chmNode{hash, key})
	}
	if binCount >= chmTreeifyThreshold {
		m.treeifyBin(int(hash) & (n - 1))
	}
	m.addCount()
}

func (m *chm) treeifyBin(index int) {
	n := len(m.table)
	if n < chmMinTreeifyCapacity {
		m.tryPresize(n << 1)
		return
	}
	if bin := &m.table[index]; !bin.tree {
		bin.tree = true // TreeBin(hd)：first 链保持链表顺序
	}
}

func (m *chm) tryPresize(size int) {
	c := chmMaxCapacity
	if size < chmMaxCapacity>>1 {
		c = tableSizeFor(size + size>>1 + 1)
	}
	for m.sizeCtl >= 0 {
		n := len(m.table)
		if c <= m.sizeCtl || n >= chmMaxCapacity {
			break
		}
		m.transfer()
	}
}

func (m *chm) addCount() {
	m.count++
	for m.count >= m.sizeCtl && len(m.table) < chmMaxCapacity {
		m.transfer()
	}
}

func (m *chm) transfer() {
	n := len(m.table)
	next := make([]chmBin, n<<1)
	for i := n - 1; i >= 0; i-- {
		bin := m.table[i]
		if len(bin.nodes) == 0 {
			continue
		}
		var lo, hi []chmNode
		if bin.tree {
			for _, node := range bin.nodes {
				if int(node.hash)&n == 0 {
					lo = append(lo, node)
				} else {
					hi = append(hi, node)
				}
			}
			next[i] = chmBin{nodes: lo, tree: len(lo) > chmUntreeifyThreshold}
			next[i+n] = chmBin{nodes: hi, tree: len(hi) > chmUntreeifyThreshold}
			continue
		}
		runBit := int(bin.nodes[0].hash) & n
		lastRun := 0
		for j := 1; j < len(bin.nodes); j++ {
			if b := int(bin.nodes[j].hash) & n; b != runBit {
				runBit, lastRun = b, j
			}
		}
		if runBit == 0 {
			lo = append(lo, bin.nodes[lastRun:]...)
		} else {
			hi = append(hi, bin.nodes[lastRun:]...)
		}
		for j := 0; j < lastRun; j++ {
			node := bin.nodes[j]
			if int(node.hash)&n == 0 {
				lo = append([]chmNode{node}, lo...)
			} else {
				hi = append([]chmNode{node}, hi...)
			}
		}
		next[i] = chmBin{nodes: lo}
		next[i+n] = chmBin{nodes: hi}
	}
	m.table = next
	m.sizeCtl = (n << 1) - (n >> 1)
}

// tableSizeFor 不小于 c 的 2 的幂。
func tableSizeFor(c int) int {
	n := 1
	for n < c && n < chmMaxCapacity {
		n <<= 1
	}
	return n
}
