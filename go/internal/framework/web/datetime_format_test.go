package web

import (
	"bufio"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
)

// datetimeFormatCases testdata/datetime_format_probe.tsv 的行数：文件被截短时失败，而不是少比对几条。
const datetimeFormatCases = 43

var probeEscape = regexp.MustCompile(`\\u([0-9a-f]{4})`)

// TestPropTimeMatchesSpring 期望来自 output/family-six-system-infra.PUzvG2/go/r7/date-probe/DateProbe.java 在
// JDK 17.0.17、Spring 6.2.19 上的实跑：DataBinder + DefaultFormattingConversionService 绑定
// `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime beginTime`（JobLogPageReqVO 的写法）。
// 每行 [输入（\uXXXX 转义，String[] 用 | 分隔）, 源类型, null / LocalDateTime#toString / ERROR 消息]。
// `+12026-…` 一条是已登记差异（go/AGENTS.md 第 13 节）：Java 的 ISO 回退接受带符号的 5 位年份，Go 按格式错误。
func TestPropTimeMatchesSpring(t *testing.T) {
	file, err := os.Open(filepath.Join("testdata", "datetime_format_probe.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	unescape := func(s string) string {
		return probeEscape.ReplaceAllStringFunc(s, func(m string) string {
			code, _ := strconv.ParseUint(m[2:], 16, 32)
			return string(rune(code))
		})
	}
	scanner := bufio.NewScanner(file)
	cases := 0
	for scanner.Scan() {
		cols := strings.SplitN(scanner.Text(), "\t", 3)
		if len(cols) != 3 {
			t.Fatalf("格式不对: %q", scanner.Text())
		}
		cases++
		values := []string{unescape(cols[0])}
		if cols[1] == "String[]" {
			values = strings.Split(unescape(cols[0]), "|")
		}
		// 探针的字段只带 @DateTimeFormat（真实 VO 的注解顺序由 TestHandDateTimeMatchesJava 对照）
		got, err := Params{query: url.Values{"beginTime": values}}.PropTime("beginTime", DateTimeAnnotations(dateTimeFormatAnnotation))
		want := unescape(cols[2])
		if strings.HasPrefix(cols[0], "+") && want != "null" && !strings.HasPrefix(want, "ERROR ") {
			if err == nil {
				t.Errorf("%q: 带符号的 5 位年份应按格式错误（已登记差异），得到 %v", values, got)
			}
			continue
		}
		switch {
		case strings.HasPrefix(want, "ERROR "):
			if err == nil {
				t.Errorf("%q: Java 报错，Go 得到 %v", values, got)
				continue
			}
			if msg := err.(*exception.ServiceError).Msg; msg != "请求参数不正确:"+strings.TrimPrefix(want, "ERROR ") {
				t.Errorf("%q: 消息不同\nJava %s\nGo   %s", values, want, msg)
			}
		case err != nil:
			t.Errorf("%q: Java %s，Go 报错 %v", values, want, err)
		case want == "null":
			if got != nil {
				t.Errorf("%q: Java null，Go %v", values, got)
			}
		case got == nil:
			t.Errorf("%q: Java %s，Go nil", values, want)
		case javaLocalDateTime(*got) != want:
			t.Errorf("%q: Java %s，Go %s", values, want, javaLocalDateTime(*got))
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != datetimeFormatCases {
		t.Fatalf("用例 %d 条，期望 %d 条", cases, datetimeFormatCases)
	}
}

// javaLocalDateTime LocalDateTime#toString：秒与纳秒都为 0 时省略秒，小数按 3、6、9 位输出。
func javaLocalDateTime(t time.Time) string {
	text := t.Format("2006-01-02T15:04")
	if t.Second() == 0 && t.Nanosecond() == 0 {
		return text
	}
	text += fmt.Sprintf(":%02d", t.Second())
	switch nanos := t.Nanosecond(); {
	case nanos == 0:
	case nanos%1_000_000 == 0:
		text += fmt.Sprintf(".%03d", nanos/1_000_000)
	case nanos%1_000 == 0:
		text += fmt.Sprintf(".%06d", nanos/1_000)
	default:
		text += fmt.Sprintf(".%09d", nanos)
	}
	return text
}
