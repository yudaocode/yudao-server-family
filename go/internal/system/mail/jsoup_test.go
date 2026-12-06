package mail

import (
	"bufio"
	"compress/gzip"
	"encoding/base64"
	"io"
	"os"
	"strings"
	"testing"
)

// jsoupCaseCount 是 testdata/jsoup_cases.tsv.gz 的用例总数（手选 2743 + 随机 4000 + 变异 2000），文件被截断时测试失败。
const jsoupCaseCount = 8743

// TestFormatHTMLMatchesJsoup 逐字节比对 FormatHTML 与 Jsoup 1.24.1 的实测输出。
//
// 语料与期望值的生成方式：
//   - 生成器：output/go/mail-probe/corpus/gen_corpus.py。
//     python3 -I gen_corpus.py <mail-probe 目录> 20260722 4000 <前缀> 2000
//     手选用例 2743 个（mail-probe/c1.txt..c3.txt、生成器内置的各状态/插入模式用例、全部 2125 个 HTML5 实体名的批量用例、
//     深嵌套/超多属性/超长文本等极端用例），随机用例 4000 个（种子 20260722，由标签、属性、实体、注释、特殊字符的文法拼接）。
//     变异用例 2000 个（对手选用例做字符级删除/插入/拼接，独立随机源 seed*31+7）。顺序为手选、随机、变异。
//   - 期望值：output/go/mail-probe/run.sh <前缀>.in.b64 <前缀>.out.b64，对应 Probe.java 的 format
//     （Jsoup 1.24.1，与 Java 的 formatMailTemplateContent 参数替换之后一致）。
//   - 打包：python3 -I pack.py <前缀>.in.b64 <前缀>.out.b64 testdata/jsoup_cases.tsv.gz。
//     每行为 base64(输入) TAB base64(输出)，整体 gzip。
func TestFormatHTMLMatchesJsoup(t *testing.T) {
	total := runJsoupCases(t, "testdata/jsoup_cases.tsv.gz")
	if total != jsoupCaseCount {
		t.Fatalf("用例数 = %d，期望 %d", total, jsoupCaseCount)
	}
}

// TestFormatHTMLExtraCorpus 用环境变量 JSOUP_EXTRA_CASES 指向的额外语料（格式同 jsoup_cases.tsv.gz，可为未压缩 .tsv）
// 做临时差分，未设置时跳过；换种子扩大随机语料时使用。
func TestFormatHTMLExtraCorpus(t *testing.T) {
	path := os.Getenv("JSOUP_EXTRA_CASES")
	if path == "" {
		t.Skip("未设置 JSOUP_EXTRA_CASES")
	}
	runJsoupCases(t, path)
}

// runJsoupCases 读取语料并比对，返回用例数。
func runJsoupCases(t *testing.T, path string) int {
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var r io.Reader = f
	if strings.HasSuffix(path, ".gz") {
		zr, err := gzip.NewReader(f)
		if err != nil {
			t.Fatal(err)
		}
		defer zr.Close()
		r = zr
	}
	sc := bufio.NewScanner(r)
	sc.Buffer(make([]byte, 1<<20), 1<<26)
	total, bad := 0, 0
	for sc.Scan() {
		parts := strings.Split(sc.Text(), "\t")
		if len(parts) != 2 {
			t.Fatalf("第 %d 行格式错误", total+1)
		}
		in, err1 := base64.StdEncoding.DecodeString(parts[0])
		want, err2 := base64.StdEncoding.DecodeString(parts[1])
		if err1 != nil || err2 != nil {
			t.Fatalf("第 %d 行 base64 错误", total+1)
		}
		total++
		got := FormatHTML(string(in))
		if got != string(want) {
			bad++
			if bad <= 5 {
				t.Errorf("用例 %d 不一致\n输入: %s\n期望: %s\n实际: %s", total, abbreviateJsoupCase(string(in)), abbreviateJsoupCase(string(want)), abbreviateJsoupCase(got))
			}
		}
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	if bad > 0 {
		t.Errorf("共 %d/%d 个用例不一致", bad, total)
	}
	return total
}

func abbreviateJsoupCase(s string) string {
	const max = 600
	if len(s) > max {
		s = s[:max] + "...(截断)"
	}
	return strings.NewReplacer("\n", "\\n", "\r", "\\r", "\x00", "\\0").Replace(s)
}
