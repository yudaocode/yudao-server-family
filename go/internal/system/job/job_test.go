package job

import (
	"bufio"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"
)

// TestConcurrentHashMapOrder 与 JDK 17 的 ConcurrentHashMap 遍历顺序对照（testdata 由 ChmOrder.java 生成：
// 按编号升序放入，记录 keySet 顺序）。
func TestConcurrentHashMapOrder(t *testing.T) {
	file, err := os.Open("testdata/chm_order.tsv")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	scanner.Buffer(make([]byte, 1<<20), 1<<20)
	total, mismatched := 0, 0
	for scanner.Scan() {
		in, out, _ := strings.Cut(scanner.Text(), "\t")
		keys, want := parseKeys(t, in), parseKeys(t, out)
		total++
		if got := concurrentHashMapOrder(keys); !slices.Equal(got, want) {
			mismatched++
			if mismatched <= 3 {
				t.Errorf("keys=%v\n got=%v\nwant=%v", keys, got, want)
			}
		}
	}
	if total != 600 || mismatched != 0 {
		t.Fatalf("共 %d 组，不一致 %d 组", total, mismatched)
	}
}

func parseKeys(t *testing.T, text string) []int64 {
	t.Helper()
	var keys []int64
	for _, field := range strings.Fields(text) {
		key, err := strconv.ParseInt(field, 10, 64)
		if err != nil {
			t.Fatal(err)
		}
		keys = append(keys, key)
	}
	return keys
}

func TestJSONString(t *testing.T) {
	if got := jsonString("用户数量：3\"\\\n\x01"); got != `"用户数量：3\"\\\n\u0001"` {
		t.Fatalf("got %s", got)
	}
}
