package web

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// TestSpringFilenameMatchesJava 期望来自 output/go/spring-filename-probe/FilenameProbe.java 在 JDK 17.0.17、
// Spring 6.2.19 上的实跑（testdata/spring_filename_probe.jsonl，每行 [部件头, getFilename() 或 null, 异常类名或 null]）。
// 编码字用 GBK 的一条是已知差异（只支持 UTF-8、ISO-8859-1、US-ASCII），Go 保留原值。
func TestSpringFilenameMatchesJava(t *testing.T) {
	file, err := os.Open(filepath.Join("testdata", "spring_filename_probe.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	cases := 0
	for scanner.Scan() {
		var item [3]*string
		if err := json.Unmarshal(scanner.Bytes(), &item); err != nil {
			t.Fatal(err)
		}
		header, want := *item[0], item[1]
		cases++
		if item[2] != nil {
			if springDispositionValid(header) {
				t.Errorf("%q: Java 抛 %s，Go 认为能解析", header, *item[2])
			}
			continue
		}
		if !springDispositionValid(header) {
			t.Errorf("%q: Java 能解析，Go 认为不能", header)
			continue
		}
		got := springFilename(header)
		if strings.Contains(header, "?GBK?") {
			if got == nil || *got != strings.TrimSuffix(strings.SplitN(header, `filename="`, 2)[1], `"`) {
				t.Errorf("%q: GBK 编码字应保留原值，得到 %v", header, got)
			}
			continue
		}
		switch {
		case want == nil && got != nil:
			t.Errorf("%q: Java null，Go %q", header, *got)
		case want != nil && got == nil:
			t.Errorf("%q: Java %q，Go nil", header, *want)
		case want != nil && *got != *want:
			t.Errorf("%q: Java %q，Go %q", header, *want, *got)
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != 54 {
		t.Fatalf("用例 %d 条，期望 54 条", cases)
	}
}
