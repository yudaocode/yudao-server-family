package mail

import (
	"bufio"
	"os"
	"strconv"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/javajson"
)

// unescapeProbe 还原探针输入：`\uXXXX` 为一个 UTF-16 码元（样本里没有代理对）。
func unescapeProbe(t *testing.T, s string) string {
	t.Helper()
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == '\\' && i+5 < len(s)+0 && s[i+1] == 'u' {
			n, err := strconv.ParseUint(s[i+2:i+6], 16, 16)
			if err != nil {
				t.Fatalf("样本 %q：%v", s, err)
			}
			b.WriteRune(rune(n))
			i += 5
			continue
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

// TestIsEmailMatchesHutool 期望值来自 Hutool 5.8.48 Validator.isEmail 实跑（output/go/mail-email-probe，JDK 17）。
func TestIsEmailMatchesHutool(t *testing.T) {
	file, err := os.Open("testdata/hutool_is_email.tsv")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	count, valid := 0, 0
	for scanner.Scan() {
		want, input, ok := strings.Cut(scanner.Text(), "\t")
		if !ok {
			t.Fatalf("格式不正确：%q", scanner.Text())
		}
		value := unescapeProbe(t, input)
		if got := isEmail(value); strconv.FormatBool(got) != want {
			t.Errorf("isEmail(%q) = %v，Hutool 为 %s", value, got, want)
		}
		count++
		if want == "true" {
			valid++
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if count != 5039 || valid != 279 {
		t.Fatalf("样本 %d 条（合法 %d 条），期望 5039、279", count, valid)
	}
}

func TestSplitMails(t *testing.T) {
	text := " a@b.c ,,　x@y.z ,"
	got := splitMails(&text)
	if len(got) != 2 || got[0] != "a@b.c" || got[1] != "x@y.z" {
		t.Fatalf("%q", got)
	}
	empty := ""
	if got := splitMails(&empty); got == nil || len(got) != 0 {
		t.Fatalf("空串应为空列表：%#v", got)
	}
	if splitMails(nil) != nil {
		t.Fatal("NULL 应为 null")
	}
	// U+200C、U+180E 按 hutool CharUtil.isBlankChar 去掉；U+0085、U+200B 不算空白（output/go/oauth2-probe 实跑）
	edge := "\u200c\u180ea@b.c\u200c,\u0085p@q.r\u200b"
	if got := splitMails(&edge); len(got) != 2 || got[0] != "a@b.c" || got[1] != "\u0085p@q.r\u200b" {
		t.Fatalf("%q", got)
	}
}

func TestParseTitleAndContentParams(t *testing.T) {
	got := parseTitleAndContentParams("{a}{b}{a}", "{c}{b}{c}{d}")
	if strings.Join(got, ",") != "a,b,a,c,d" {
		t.Fatalf("%q", got)
	}
}

func parseJSONValue(t *testing.T, text string) javajson.Value {
	t.Helper()
	value, err := javajson.Parse([]byte(text), 0)
	if err != nil {
		t.Fatal(err)
	}
	return value
}

func TestFormatMailTitle(t *testing.T) {
	// 依次替换：&amp;lt; 先成 &lt; 再成 <；&nbsp; 为普通空格
	if got := formatMailTitle("&amp;lt;b&gt;&nbsp;&#39;&quot;", parseJSONValue(t, `{}`)); got != `<b> '"` {
		t.Fatalf("%q", got)
	}
}
