package filetype

import (
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// 差分模糊测试：语料由 output/go/tika-probe 的 Fuzz.java 随机生成并在 Java 侧实跑。
// 默认不跑（语料较大不入库），设置 TIKA_FUZZ_DIR 指向包含 fuzz_xml.tsv、fuzz_names.tsv 的目录即可：
//
//	TIKA_FUZZ_DIR=output/go/tika-probe/results go test ./internal/infra/file/filetype/ -run Fuzz
func fuzzDir(t *testing.T) string {
	dir := os.Getenv("TIKA_FUZZ_DIR")
	if dir == "" {
		t.Skip("未设置 TIKA_FUZZ_DIR，跳过差分模糊测试")
	}
	return dir
}

func readFuzz(t *testing.T, name string) [][]string {
	raw, err := os.ReadFile(filepath.Join(fuzzDir(t), name))
	if err != nil {
		t.Fatal(err)
	}
	var rows [][]string
	for _, line := range strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n") {
		rows = append(rows, strings.Split(line, "\t"))
	}
	return rows
}

func TestFuzzXMLRoot(t *testing.T) {
	rows := readFuzz(t, "fuzz_xml.tsv")
	fails := 0
	for _, row := range rows {
		data, err := hex.DecodeString(row[0])
		if err != nil {
			t.Fatal(err)
		}
		got := "NULL"
		if root, ok := extractRootElement(data); ok {
			got = "{" + root.ns + "}" + root.local
		}
		if got != row[1] {
			fails++
			if fails <= 30 {
				t.Errorf("extractRootElement(%q) = %s，Xerces 为 %s", data, got, row[1])
			}
		}
	}
	t.Logf("XML 根元素模糊用例 %d 条，不一致 %d", len(rows), fails)
}

func TestFuzzNames(t *testing.T) {
	rows := readFuzz(t, "fuzz_names.tsv")
	fails := 0
	for _, row := range rows {
		name := unescapeTSV(t, row[0])
		got1, got2 := Detect(nil, name), Detect([]byte("hello"), name)
		if got1 != row[1] || got2 != row[2] {
			fails++
			if fails <= 30 {
				t.Errorf("Detect(%q): 空内容 %q 文本 %q，Java 为 %q %q", row[0], got1, got2, row[1], row[2])
			}
		}
	}
	t.Logf("文件名模糊用例 %d 条，不一致 %d", len(rows), fails)
}

// TestFuzzDetect 对语料做截断、翻转、前后拼接、换头等变异后，逐条比对 Detect 与 Java 的 `tika.detect(data[, name])`。
func TestFuzzDetect(t *testing.T) { compareDetectFile(t, "fuzz_detect.tsv") }

func compareDetectFile(t *testing.T, file string) {
	rows := readFuzz(t, file)
	fails := 0
	for _, row := range rows {
		data, err := hex.DecodeString(row[0])
		if err != nil {
			t.Fatal(err)
		}
		name := unescapeTSV(t, row[1])
		if got := Detect(data, name); got != row[2] {
			fails++
			if fails <= 30 {
				t.Errorf("Detect(%x, %q) = %q，Java 为 %q", data, row[1], got, row[2])
			}
		}
	}
	t.Logf("%s 用例 %d 条，不一致 %d", file, len(rows), fails)
}
