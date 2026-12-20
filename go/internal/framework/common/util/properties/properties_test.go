package properties

import (
	"bufio"
	"errors"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"unicode/utf16"
)

// TestMatchesJava testdata/inputs 下每个文件按 Properties#load 解析后的遍历顺序与键值，和 JDK 17.0.17 实跑的
// testdata/expected.tsv（output/go/redis-monitor-probe 的 PropsProbe，按 entrySet 顺序，forEach 顺序相同）逐条一致。
// 输入有 Redis 7.4、6.0 的 INFO 与 INFO commandstats 原文、语法边界，以及按 spread(hash) 构造的桶冲突
// （树化、表长不足 64 时的 tryPresize、TreeBin 拆分与退回链表、同键覆盖）。
func TestMatchesJava(t *testing.T) {
	expected := readExpected(t)
	files, err := filepath.Glob("testdata/inputs/*")
	if err != nil {
		t.Fatal(err)
	}
	sort.Strings(files)
	if len(files) != 28 || len(expected) != 26 {
		t.Fatalf("输入 %d 个、期望 %d 个文件，与探针不符", len(files), len(expected))
	}
	for _, file := range files {
		name := filepath.Base(file)
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		entries, err := Load(string(data))
		want := expected[name]
		if len(want) == 1 && want[0].Key == "!ERROR" {
			if !errors.Is(err, ErrMalformedUnicode) {
				t.Errorf("%s：Java %s，Go %v", name, want[0].Value, err)
			}
			continue
		}
		if err != nil {
			t.Errorf("%s：%v", name, err)
			continue
		}
		if len(entries) != len(want) {
			t.Errorf("%s：Go %d 条，Java %d 条", name, len(entries), len(want))
			continue
		}
		for i := range want {
			if entries[i] != want[i] {
				t.Errorf("%s 第 %d 条：Go %q，Java %q", name, i, entries[i], want[i])
				break
			}
		}
	}
}

// readExpected 按文件分组；空文件、只有注释的文件没有行。
func readExpected(t *testing.T) map[string][]Entry {
	t.Helper()
	f, err := os.Open("testdata/expected.tsv")
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = f.Close() }()
	result := map[string][]Entry{}
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		parts := strings.SplitN(scanner.Text(), "\t", 3)
		if len(parts) != 3 {
			t.Fatalf("期望文件格式不对：%q", scanner.Text())
		}
		if parts[1] == "!ORDER" {
			t.Fatalf("%s：Java forEach 与 entrySet 顺序不同", parts[0])
		}
		if parts[1] == "!ERROR" {
			result[parts[0]] = append(result[parts[0]], Entry{Key: parts[1], Value: parts[2]})
			continue
		}
		result[parts[0]] = append(result[parts[0]], Entry{Key: unescape(t, parts[1]), Value: unescape(t, parts[2])})
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	return result
}

// unescape 还原探针的转义：`\\` 与 `\uXXXX`（UTF-16 码元）。
func unescape(t *testing.T, text string) string {
	t.Helper()
	var units []uint16
	for i := 0; i < len(text); i++ {
		c := text[i]
		if c != '\\' {
			units = append(units, uint16(c))
			continue
		}
		if text[i+1] == '\\' {
			units = append(units, '\\')
			i++
			continue
		}
		value, err := strconv.ParseUint(text[i+2:i+6], 16, 16)
		if err != nil {
			t.Fatalf("转义不对：%q", text)
		}
		units = append(units, uint16(value))
		i += 5
	}
	return string(utf16.Decode(units))
}

// TestTableShape 直接检查几处容易写错的模拟：初始表长、tryPresize 的跳跃与 lastRun 拆分。
func TestTableShape(t *testing.T) {
	table := newTable(8)
	if table.sizeCtl != 16 {
		t.Fatalf("ConcurrentHashMap(8) 的 sizeCtl 应为 16，得到 %d", table.sizeCtl)
	}
	put := func(key string) { table.put(utf16.Encode([]rune(key)), nil) }
	put("a")
	if len(table.bins) != 16 || table.sizeCtl != 12 {
		t.Fatalf("建表后：表长 %d、sizeCtl %d", len(table.bins), table.sizeCtl)
	}
	// 「Aa」「BB」的 hashCode 相同：四段组合出 16 个同哈希的键。前 8 个追加后链表长 8；再覆盖第 1 个不扩容
	// （binCount 为 1）；第 9 个追加时 binCount 为 8，表长 16 时 tryPresize(32) 一路扩到 128
	// （c = tableSizeFor(49) = 64，扩到 sizeCtl 不小于 64 为止）
	var keys []string
	for i := 0; i < 16; i++ {
		var b strings.Builder
		for bit := 3; bit >= 0; bit-- {
			if i>>bit&1 == 0 {
				b.WriteString("Aa")
			} else {
				b.WriteString("BB")
			}
		}
		keys = append(keys, b.String())
	}
	for _, key := range keys[:8] {
		put(key)
	}
	put(keys[0])
	if len(table.bins) != 16 || table.count != 9 {
		t.Fatalf("同键覆盖不应扩容或计数：表长 %d、%d 个", len(table.bins), table.count)
	}
	put(keys[8])
	if len(table.bins) != 128 || table.sizeCtl != 96 {
		t.Fatalf("树化触发 tryPresize 后：表长 %d、sizeCtl %d", len(table.bins), table.sizeCtl)
	}
	// 表长已到 64 以上：第 10 个先追加到链表末尾，再整条转成 TreeBin（顺序不变）；之后的新键放在 first 链最前面
	put(keys[9])
	index := (len(table.bins) - 1) & int(spread(hashCode(utf16.Encode([]rune(keys[0])))))
	b := table.bins[index]
	keyAt := func(i int) string { return string(utf16.Decode(b.nodes[i].key)) }
	if !b.tree || keyAt(0) != keys[0] || keyAt(len(b.nodes)-1) != keys[9] {
		t.Fatalf("应为 TreeBin 且保持链表顺序：tree=%v 首个 %q 末个 %q", b.tree, keyAt(0), keyAt(len(b.nodes)-1))
	}
	put(keys[10])
	if keyAt(0) != keys[10] {
		t.Fatalf("TreeBin 的新键应在最前：%q", keyAt(0))
	}
}
