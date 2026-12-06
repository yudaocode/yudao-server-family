package filetype

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"sort"
	"strings"
	"testing"
	"unicode/utf16"
)

// escapeDump 对应探针 DumpModel.esc：反斜杠与非可打印 ASCII 转成 \uXXXX。
func escapeDump(s string) string {
	var b strings.Builder
	for _, u := range utf16.Encode([]rune(s)) {
		switch {
		case u == '\\':
			b.WriteString(`\\`)
		case u < 0x20 || u > 0x7e:
			fmt.Fprintf(&b, `\u%04x`, u)
		default:
			b.WriteByte(byte(u))
		}
	}
	return b.String()
}

// buildModelDump 生成与 Java 探针 DumpModel 同格式的内部模型转储，用于逐行比对 magic 排序、root-XML、
// 文件名模式和类型表。
func buildModelDump(t *testing.T, m *mimeTypes) string {
	t.Helper()
	var sb strings.Builder
	for i, mg := range m.magics {
		fmt.Fprintf(&sb, "M\t%d\t%d\t%d\t%s\t%s\n", i, mg.priority, mg.size(), mg.typ.name(), escapeDump(mg.str))
	}
	for i, x := range m.xmls {
		for _, r := range x.rootXML {
			ns, local := r.namespaceURI, r.localName
			if ns == "" {
				ns = "null"
			}
			if local == "" {
				local = "null"
			}
			fmt.Fprintf(&sb, "X\t%d\t%s\t%s\t%s\n", i, x.name(), escapeDump(ns), escapeDump(local))
		}
	}
	keys := func(mp map[string]*mimeType) []string {
		ks := make([]string, 0, len(mp))
		for k := range mp {
			ks = append(ks, k)
		}
		sort.Slice(ks, func(i, j int) bool { return javaCompareStrings(ks[i], ks[j]) < 0 })
		return ks
	}
	for _, k := range keys(m.patterns.names) {
		fmt.Fprintf(&sb, "N\t%s\t%s\n", escapeDump(k), m.patterns.names[k].name())
	}
	for _, k := range keys(m.patterns.extensions) {
		fmt.Fprintf(&sb, "E\t%s\t%s\n", escapeDump(k), m.patterns.extensions[k].name())
	}
	for _, g := range m.patterns.sortedGlobs {
		fmt.Fprintf(&sb, "G\t%s\t%s\n", escapeDump(g.key), g.typ.name())
	}
	fmt.Fprintf(&sb, "L\t%d\t%d\n", m.patterns.minExtLen, m.patterns.maxExtLen)
	for _, k := range keys(m.types) {
		mt := m.types[k]
		sup := m.registry.getSupertype(mt.typ)
		supStr := "null"
		if sup != nil {
			supStr = sup.String()
		}
		var aliases []string
		for a, canonical := range m.registry.registry {
			if canonical.equals(mt.typ) && a != mt.typ.String() {
				aliases = append(aliases, a)
			}
		}
		sort.Slice(aliases, func(i, j int) bool { return javaCompareStrings(aliases[i], aliases[j]) < 0 })
		fmt.Fprintf(&sb, "T\t%s\t%s\t%t\t%s\t%s\t%s\n", k, mt.name(), mt.interpreted,
			strings.Join(mt.extensions, ","), supStr, strings.Join(aliases, ","))
	}
	return sb.String()
}

// TestModelDump 把 Go 解析 tika-mimetypes.xml 后的内部模型与 Java 探针 DumpModel 的转储比对。
// 转储全文约 300KB，不入库，仓库里只保存 SHA-256；用环境变量 TIKA_MODEL_DUMP 指定输出路径可得到 Go 侧全文，
// 与 output/go/tika-probe/results/model-java.tsv 用 diff 对照。
func TestModelDump(t *testing.T) {
	m, err := getDefaultMimeTypes()
	if err != nil {
		t.Fatal(err)
	}
	dump := buildModelDump(t, m)
	if path := os.Getenv("TIKA_MODEL_DUMP"); path != "" {
		if err := os.WriteFile(path, []byte(dump), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	want, err := os.ReadFile("testdata/model.sha256")
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256([]byte(dump))
	if got := hex.EncodeToString(sum[:]); got != strings.TrimSpace(string(want)) {
		t.Fatalf("内部模型转储与 Java 不一致：got %s want %s（设置 TIKA_MODEL_DUMP 导出后与 results/model-java.tsv 对比）",
			got, strings.TrimSpace(string(want)))
	}
}
