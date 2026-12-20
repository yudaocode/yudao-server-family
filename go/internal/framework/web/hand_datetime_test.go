package web

import (
	"bufio"
	"encoding/json"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
)

// handDateTimeCases testdata/hand_datetime_java_probe.tsv 的行数：23 个 LocalDateTime[] 字段各 17 条、JobLogPageReqVO
// 的两个 LocalDateTime 各 6 条。文件被截短时失败，而不是少比对几条。
const handDateTimeCases = 23*17 + 2*6

// handDateTimeAnnotations 手写 VO 的 @DateTimeFormat 是否声明在 @Schema 之前（9be291b8 源码，探针实跑同样的顺序）；
// 不在表里的为 @Schema 在前。各 handler 的 b.TimeRange、b.Time 传同样的顺序，经 HTTP 的核对在 E2E test_hand_datetime_query.py。
var handDateTimeAnnotations = map[string]DateTimeAnnotations{
	"TenantPageReqVO": FormatThenSchema, "TenantPackagePageReqVO": FormatThenSchema, "SmsChannelPageReqVO": FormatThenSchema,
	"SmsTemplatePageReqVO": FormatThenSchema, "SmsLogPageReqVO": FormatThenSchema, "DictTypePageReqVO": FormatThenSchema,
	"ApiErrorLogPageReqVO": FormatThenSchema, "JobLogPageReqVO": FormatThenSchema,
}

// TestHandDateTimeMatchesJava 期望来自 output/family-six-system-infra.PUzvG2/go/r23/java-hand-probe/HandProbe.java：
// JDK 17.0.17、Spring 6.2.19 的 standalone MockMvc（WebConversionService、yudao GlobalExceptionHandler）直接绑定固定
// Java 9be291b8 模块 jar 里的真实分页 VO。每行 [VO, 字段, ARRAY/SINGLE, 查询串, HTTP 状态与响应体]：业务码 400 的比较
// 完整文案，成功的比较绑定出的取值（LocalDateTime#toString，数组只比前两个元素，mapper 的 betweenIfPresent 只用这两个）。
// 92acd26 手写分页端点实测的五条空格分隔尾点（文件、配置、API 访问与错误日志的 `v,v`，任务日志的单个值）在其中。
func TestHandDateTimeMatchesJava(t *testing.T) {
	file, err := os.Open(filepath.Join("testdata", "hand_datetime_java_probe.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	saved := TimeZone()
	defer SetTimeZone(saved)
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	SetTimeZone(shanghai)
	scanner := bufio.NewScanner(file)
	scanner.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	cases := 0
	for scanner.Scan() {
		cols := strings.Split(scanner.Text(), "\t")
		if len(cols) != 5 || !strings.HasPrefix(cols[4], "200 ") {
			t.Fatalf("格式不对: %q", scanner.Text())
		}
		cases++
		vo, field, kind, rawQuery := cols[0], cols[1], cols[2], cols[3]
		var java struct {
			Code int     `json:"code"`
			Msg  string  `json:"msg"`
			Data *string `json:"data"`
		}
		if err := json.Unmarshal([]byte(strings.TrimPrefix(cols[4], "200 ")), &java); err != nil {
			t.Fatalf("%s %s：%v", vo, rawQuery, err)
		}
		query, err := url.ParseQuery(rawQuery)
		if err != nil {
			t.Fatal(err)
		}
		annotations, ok := handDateTimeAnnotations[vo]
		if !ok {
			annotations = SchemaThenFormat
		}
		params := Params{query: query}
		var got []*time.Time
		if kind == "ARRAY" {
			value, _, bindErr := params.PropTimeRange(field, annotations)
			got, err = value[:], bindErr
		} else {
			value, bindErr := params.PropTime(field, annotations)
			got, err = []*time.Time{value}, bindErr
		}
		if java.Code != 0 {
			if err == nil {
				t.Errorf("%s %s：Java %d「%s」，Go 成功 %v", vo, rawQuery, java.Code, java.Msg, got)
			} else if msg := err.(*exception.ServiceError).Msg; java.Code != 400 || msg != java.Msg {
				t.Errorf("%s %s：文案不同\nJava %d %s\nGo   %s", vo, rawQuery, java.Code, java.Msg, msg)
			}
			continue
		}
		if err != nil {
			t.Errorf("%s %s：Java 成功，Go 报错 %v", vo, rawQuery, err)
			continue
		}
		want := probeFieldValues(*java.Data, field)
		for index := 0; index < len(got); index++ {
			expected := "null"
			if index < len(want) {
				expected = want[index]
			}
			actual := "null"
			if got[index] != nil {
				actual = javaLocalDateTime(*got[index])
			}
			if actual != expected {
				t.Errorf("%s %s：第 %d 个 Java %s，Go %s", vo, rawQuery, index, expected, actual)
			}
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != handDateTimeCases {
		t.Fatalf("用例 %d 条，期望 %d 条", cases, handDateTimeCases)
	}
}

// probeFieldValues 探针响应 data（`字段=值;字段=值`，数组按 Arrays#toString）里 field 的各元素文本，null 与空数组
// （`name=` 空串，Java 得到 `[]`，查询同样不加条件）为空列表。
func probeFieldValues(data, field string) []string {
	for _, part := range strings.Split(data, ";") {
		value, ok := strings.CutPrefix(part, field+"=")
		if !ok || value == "null" || value == "[]" {
			continue
		}
		return strings.Split(strings.Trim(value, "[]"), ", ")
	}
	return nil
}
