package filetype

import (
	"archive/zip"
	"bytes"
	"compress/gzip"
	"encoding/hex"
	"io"
	"os"
	"strings"
	"testing"
	"unicode/utf16"
)

// 用例表由 output/go/tika-probe 里的 Java 探针（JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成：
//   - testdata/corpus.zip     合成的最小文件头语料（不含任何受版权保护的文件）
//   - testdata/detect_cases.tsv   语料 id、文件名（转义写法，`\N` 表示 null）、期望类型，对应 FileTypeUtils#getMineType(byte[], String)
//   - testdata/name_cases.tsv     仅文件名，对应 getMineType(String)
//   - testdata/ext_cases.tsv      类型串、期望扩展名（`\N` 为 Java 返回 null）、isImage、isScriptable
//   - testdata/xml_root_cases.tsv XmlRootExtractor 对小片段的根元素结果
//   - testdata/magic_samples.tsv.gz 为 849 条 magic 中的 847 条（正则 x-ms-owner、x-dbf 由语料覆盖）各合成的命中样本及变体

// knownDifferences 记录已知与 Java 不一致的用例（键为「id TAB 转义后的文件名」），值是原因。
// 测试要求这些用例仍然不一致：一旦修复，条目必须删除。
var knownDifferences = map[string]string{}

// unescapeTSV 还原探针的转义：`\N` 为 null，`\\` 为反斜杠，`\uXXXX` 为 UTF-16 码元（代理对按码元成对出现）。
func unescapeTSV(t *testing.T, s string) *string {
	t.Helper()
	if s == `\N` {
		return nil
	}
	var units []uint16
	for i := 0; i < len(s); {
		if s[i] != '\\' {
			r := []rune(s[i:])[0]
			for _, u := range utf16.Encode([]rune{r}) {
				units = append(units, u)
			}
			i += len(string(r))
			continue
		}
		switch s[i+1] {
		case '\\':
			units = append(units, '\\')
			i += 2
		case 'u':
			var v uint16
			for _, c := range s[i+2 : i+6] {
				v <<= 4
				switch {
				case c >= '0' && c <= '9':
					v |= uint16(c - '0')
				case c >= 'a' && c <= 'f':
					v |= uint16(c-'a') + 10
				default:
					t.Fatalf("非法转义: %q", s)
				}
			}
			units = append(units, v)
			i += 6
		default:
			t.Fatalf("非法转义: %q", s)
		}
	}
	// 孤立代理项在 Go 字符串里无法表示，探针里只出现在成对的情形和一个单独的 \ud83d；
	// Java 里这个孤立代理项在 URI 与 isBlank 里按普通字符处理，Go 里变成 U+FFFD，效果一致。
	out := string(utf16.Decode(units))
	return &out
}

func readTSV(t *testing.T, name string) [][]string {
	t.Helper()
	raw, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	var rows [][]string
	for _, line := range strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n") {
		rows = append(rows, strings.Split(line, "\t"))
	}
	return rows
}

func loadCorpus(t *testing.T) map[string][]byte {
	t.Helper()
	raw, err := os.ReadFile("testdata/corpus.zip")
	if err != nil {
		t.Fatal(err)
	}
	zr, err := zip.NewReader(bytes.NewReader(raw), int64(len(raw)))
	if err != nil {
		t.Fatal(err)
	}
	files := map[string][]byte{}
	for _, f := range zr.File {
		rc, err := f.Open()
		if err != nil {
			t.Fatal(err)
		}
		data, err := io.ReadAll(rc)
		rc.Close()
		if err != nil {
			t.Fatal(err)
		}
		files[strings.TrimSuffix(f.Name, ".bin")] = data
	}
	return files
}

// TestDetectMatchesTika 逐条比对 Detect 与 Java 的 `tika.detect(data[, name])`。
func TestDetectMatchesTika(t *testing.T) {
	corpus := loadCorpus(t)
	rows := readTSV(t, "detect_cases.tsv")
	pass, known, fails := 0, 0, 0
	for _, row := range rows {
		id, rawName, want := row[0], row[1], row[2]
		data, ok := corpus[id]
		if !ok {
			t.Fatalf("语料缺少 %s", id)
		}
		name := unescapeTSV(t, rawName)
		got := Detect(data, name)
		key := id + "\t" + rawName
		if reason, isKnown := knownDifferences[key]; isKnown {
			if got == want {
				t.Errorf("已知差异 %q 现在一致了，请从 knownDifferences 删除（原因：%s）", key, reason)
			}
			known++
			continue
		}
		if got != want {
			fails++
			if fails <= 40 {
				t.Errorf("Detect(%s, %q) = %q，Java 为 %q", id, rawName, got, want)
			}
			continue
		}
		pass++
	}
	t.Logf("Detect 用例 %d 条：一致 %d，已知差异 %d，不一致 %d", len(rows), pass, known, fails)
}

// TestMagicSamplesMatchTika 为 Tika 的每一条 magic 合成命中样本及其变体（截断、前缀、后接 HTML），
// 逐条比对识别结果，覆盖全部 magic 的写法以及优先级、长度排序。
func TestMagicSamplesMatchTika(t *testing.T) {
	f, err := os.Open("testdata/magic_samples.tsv.gz")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	zr, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := io.ReadAll(zr)
	if err != nil {
		t.Fatal(err)
	}
	rows := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
	fails := 0
	for _, line := range rows {
		row := strings.Split(line, "\t")
		data, err := hex.DecodeString(row[0])
		if err != nil {
			t.Fatal(err)
		}
		if got := Detect(data, nil); got != row[2] {
			fails++
			if fails <= 30 {
				t.Errorf("Detect(%x) = %q，Java 为 %q", data, got, row[2])
			}
		}
	}
	t.Logf("magic 样本 %d 条，不一致 %d", len(rows), fails)
}

// TestDetectByNameMatchesTika 对应 FileTypeUtils#getMineType(String)。
func TestDetectByNameMatchesTika(t *testing.T) {
	rows := readTSV(t, "name_cases.tsv")
	fails := 0
	for _, row := range rows {
		name := unescapeTSV(t, row[0])
		if got := DetectByName(*name); got != row[1] {
			fails++
			if fails <= 40 {
				t.Errorf("DetectByName(%q) = %q，Java 为 %q", row[0], got, row[1])
			}
		}
	}
	t.Logf("DetectByName 用例 %d 条，不一致 %d", len(rows), fails)
}

// TestExtensionMatchesTika 对应 FileTypeUtils#getExtension、isImage、isScriptable。
func TestExtensionMatchesTika(t *testing.T) {
	rows := readTSV(t, "ext_cases.tsv")
	fails := 0
	for _, row := range rows {
		mime := unescapeTSV(t, row[0])
		if mime == nil {
			// 只有 isImage / isScriptable 对 null 的返回值可比，Go 没有 null 字符串
			if row[2] != "false" || row[3] != "false" {
				t.Errorf("null 的 isImage/isScriptable 应为 false/false，Java 为 %s/%s", row[2], row[3])
			}
			continue
		}
		wantExt := ""
		if p := unescapeTSV(t, row[1]); p != nil {
			wantExt = *p
		}
		gotImage, gotScriptable := IsImage(*mime), IsScriptable(*mime)
		if got := Extension(*mime); got != wantExt || (row[2] == "true") != gotImage || (row[3] == "true") != gotScriptable {
			fails++
			t.Errorf("%q: Extension=%q IsImage=%v IsScriptable=%v，Java 为 %q %s %s", row[0], got, gotImage, gotScriptable, wantExt, row[2], row[3])
		}
	}
	t.Logf("Extension 用例 %d 条，不一致 %d", len(rows), fails)
}

// TestXMLRootMatchesXerces 对应 XmlRootExtractor：小片段在 JDK 内置 Xerces 下的根元素，`{命名空间}本地名` 或 NULL。
func TestXMLRootMatchesXerces(t *testing.T) {
	rows := readTSV(t, "xml_root_cases.tsv")
	fails := 0
	for _, row := range rows {
		src := strings.NewReplacer(`\n`, "\n", `\t`, "\t", `\u0001`, "\x01", `\ufeff`, "\ufeff").Replace(row[1])
		got := "NULL"
		if root, ok := extractRootElement([]byte(src)); ok {
			got = "{" + root.ns + "}" + root.local
		}
		if got != row[0] {
			fails++
			t.Errorf("extractRootElement(%q) = %s，Xerces 为 %s", row[1], got, row[0])
		}
	}
	t.Logf("XML 根元素用例 %d 条，不一致 %d", len(rows), fails)
}

// TestDetectReaderKeepsContent：流式识别要读头部，但返回的 reader 必须仍然给出完整内容。
func TestDetectReaderKeepsContent(t *testing.T) {
	png := []byte{0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A}
	big := append(append([]byte{}, png...), bytes.Repeat([]byte{'x'}, 600*1024)...)
	for _, size := range []int{0, 1, len(png), 1000, DetectLimit - 1, DetectLimit, DetectLimit + 1, len(big)} {
		data := big[:size]
		got, r, err := DetectReader(bytes.NewReader(data), nil)
		if err != nil {
			t.Fatal(err)
		}
		all, err := io.ReadAll(r)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(all, data) {
			t.Fatalf("size=%d: 返回的 reader 内容被吞掉了：%d 字节", size, len(all))
		}
		if want := Detect(data, nil); got != want {
			t.Fatalf("size=%d: DetectReader=%q Detect=%q", size, got, want)
		}
	}
	name := "a.csv"
	if got, _, _ := DetectReader(strings.NewReader("hello"), &name); got != "text/csv" {
		t.Fatalf("文件名线索应把 text/plain 细分为 text/csv，得到 %q", got)
	}
}

type failingReader struct{ n int }

func (f *failingReader) Read(p []byte) (int, error) {
	if f.n == 0 {
		return 0, io.ErrUnexpectedEOF
	}
	f.n--
	p[0] = 'a'
	return 1, nil
}

// TestDetectReaderReturnsReadError：读取失败时直接返回错误，不退回按文件名识别（与 Java 一致）。
func TestDetectReaderReturnsReadError(t *testing.T) {
	name := "a.png"
	if _, _, err := DetectReader(&failingReader{n: 3}, &name); err == nil {
		t.Fatal("读取失败应返回错误")
	}
}

// TestKnownTikaBehaviors 固定几条调用方关心的 Tika 行为（它们同样出现在 detect_cases.tsv 里，这里写明意图）。
func TestKnownTikaBehaviors(t *testing.T) {
	svg := []byte(`<svg xmlns="http://www.w3.org/2000/svg"/>`)
	cases := []struct {
		name string
		data []byte
		file *string
		want string
	}{
		{"空内容按文件名", nil, ptr("a.png"), "image/png"},
		{"空内容没有文件名", []byte{}, nil, OctetStream},
		{"内容是 SVG 文件名是 png，仍是 svg 的 magic", svg, ptr("a.png"), "image/svg+xml"},
		{"开头有空白的 SVG 不被识别为 svg", append([]byte("\n  "), svg...), nil, "text/plain"},
		{"路径取最后一段", []byte{}, ptr("dir/sub/a.png"), "image/png"},
		{"文件名线索只能细分已识别的类型：text/plain 不会变成 image/png", []byte("hello"), ptr("a.png"), "text/plain"},
		{"text/plain 可以细分为 text/csv", []byte("hello"), ptr("a.csv"), "text/csv"},
		{"# 之前才是 path，扩展名在 fragment 里就丢失", []byte{}, ptr("a#b.png"), OctetStream},
		{"fragment 之前的 path 才是文件名", []byte{}, ptr("a.png#x.txt"), "image/png"},
		{"? 之后的 query 被丢弃", []byte{}, ptr("a.png?x=.txt"), "image/png"},
		{"含空格不是合法 URI，整串当文件名", []byte{}, ptr("a b.png"), "image/png"},
		{"%XX 按 UTF-8 解码后取最后一段", []byte{}, ptr("a%2Fb.png"), "image/png"},
		{"非法的 % 转义不是合法 URI，整串当文件名", []byte{}, ptr("a%zz.png"), "image/png"},
		{"scheme 不透明 URI 没有 path，文件名线索失效", []byte{}, ptr("a:b.png"), OctetStream},
	}
	for _, c := range cases {
		if got := Detect(c.data, c.file); got != c.want {
			t.Errorf("%s: got %q want %q", c.name, got, c.want)
		}
	}
	if DetectByName("   　") != OctetStream || DetectByName("") != OctetStream {
		t.Error("空白文件名应得到 application/octet-stream")
	}
	if !IsScriptable("image/svg+xml") || !IsScriptable("TEXT/HTML") || !IsScriptable("application/xhtml+xml") || IsScriptable("application/vnd.openxmlformats-officedocument.wordprocessingml.document") {
		t.Error("IsScriptable 与 Java 不一致")
	}
}

func ptr(s string) *string { return &s }

// BenchmarkDetect 粗测识别耗时：无 magic 命中的 64KB 文本与随机数据是最慢的路径（要把全部 magic 过一遍）。
func BenchmarkDetect(b *testing.B) {
	text := bytes.Repeat([]byte("hello world, this is plain text.\n"), 3000)
	random := make([]byte, 64*1024)
	state := uint32(1)
	for i := range random {
		state = state*1664525 + 1013904223
		random[i] = byte(state >> 24)
	}
	svg := []byte(`<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>`)
	for name, data := range map[string][]byte{"text64k": text, "random64k": random, "svg": svg} {
		b.Run(name, func(b *testing.B) {
			for i := 0; i < b.N; i++ {
				Detect(data, nil)
			}
		})
	}
}
