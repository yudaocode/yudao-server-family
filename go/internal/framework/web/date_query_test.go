package web

import (
	"bufio"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
)

// dateQueryCases testdata/date_query_java_probe.tsv 里查询的行数：三种 Accept-Language 各 EQ 40、BETWEEN 39、BETWEEN_DT 14
// （BETWEEN 有 20 条为 Go r17 追加的多个同名值与下标用例；r18 改为真实生成的注解，追加 EQ 3 条与 BETWEEN 3 条 `+0YYYY`、
// DATETIME 列的 BETWEEN 14 条）：文件被截短时失败，而不是少比对几条。
const dateQueryCases = 3 * (40 + 39 + 14)

// dateQueryKnown 已登记的差异（go/AGENTS.md 第 13 节），值为 Go 的结果，只用于 Java 不是 400 的行（Java 为 400 时一律
// 比较完整文案，r18 之前按查询串跳过、zh-CN 下能对齐的文案也没有比较）：Spring 不带注解的 LocalDate 先按随
// Accept-Language 变化的 SHORT 风格解析（不带语言头与 en-US 时 `1/2/00`，zh-CN 时 `2000/1/2`），Go 只认 ISO；超出 1–9999
// 的带符号年份 Go 按格式错误；`!name` 默认值、`name[0]` 落到非数组属性（Java 系统异常）是 Spring DataBinder 的通用写法，
// Go 的查询绑定都不认这两种参数名。
var dateQueryKnown = map[string]string{
	"birthDate=1/2/00":         "400",
	"birthDate=2000/1/2":       "400",
	"birthDate=2000/01/02":     "400",
	"birthDate=%2B12000-01-02": "400",
	"birthDate=-0001-01-01":    "400",
	"!birthDate=2000-01-02":    "null",
	"!birthDate=bad":           "null",
	"birthDate[0]=2000-01-02":  "null",
	// BETWEEN 多个同名值：带注解的转换失败后 Spring 回退为不带注解的逐元素转换，en-US（与不带语言头）接受 `1/2/00`，
	// 回退成功或改报后面那个 `yyyy-MM-dd HH:mm:ss` 的值；Go 只认 ISO，报 `1/2/00`（zh-CN 下与 Java 相同）
	"birthDate=1/2/00&birthDate=2000-01-03":            "400",
	"birthDate=2000-01-02&birthDate=1/3/00":            "400",
	"birthDate=1/2/00&birthDate=2000-01-03%2000:00:00": "400",
}

// dateQueryKnownMessage 两边都是 400 而文案不同的行（「Accept-Language 查询串」），其余 400 的行比较完整文案：不带语言头与
// en-US 时 Spring 的回退按 SHORT 格式接受 `1/2/00`，改报后面那个 `yyyy-MM-dd HH:mm:ss` 的值；zh-CN 下与 Go 相同，照常比较。
var dateQueryKnownMessage = map[string]bool{
	"- birthDate=1/2/00&birthDate=2000-01-03%2000:00:00":     true,
	"en-US birthDate=1/2/00&birthDate=2000-01-03%2000:00:00": true,
}

// TestLocalDateQueryMatchesJava 期望来自 Java 基线 9be291b8 实跑（探针
// output/family-six-system-infra.PUzvG2/go/r18/java-date-probe/DateQueryProbe.java，复制自 Node.js 车道 d3630c9，
// yudao-server.jar 的 Spring 6.2.19 MockMvc 与 yudao 的 GlobalExceptionHandler）：字段照真实生成的 pageReqVO.vm，EQ 为非
// BETWEEN 条件的 `@Schema LocalDate birthDate`，BETWEEN 为 `@Schema @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
// LocalDate[] birthDate`，BETWEEN_DT 为同样注解的 `LocalDateTime[] happenTime`，各带 `@Valid` 的 PageParam。
// 每行 [类别, Accept-Language, 查询串, HTTP 状态 + 响应体]。MockMvc 按 URI 解码，`+` 不当空格，这里改写成 `%2B` 再解析。
func TestLocalDateQueryMatchesJava(t *testing.T) {
	saved := TimeZone()
	defer SetTimeZone(saved)
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	SetTimeZone(shanghai)
	file, err := os.Open(filepath.Join("testdata", "date_query_java_probe.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	cases := 0
	for scanner.Scan() {
		cols := strings.SplitN(scanner.Text(), "\t", 4)
		if len(cols) != 4 {
			t.Fatalf("格式不对: %q", scanner.Text())
		}
		mode, query := cols[0], cols[2]
		if mode == "BODY" {
			continue
		}
		cases++
		var java struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
			Data *struct {
				BirthDate  json.RawMessage `json:"birthDate"`
				HappenTime json.RawMessage `json:"happenTime"`
			} `json:"data"`
		}
		if err := json.Unmarshal([]byte(strings.TrimPrefix(cols[3], "200 ")), &java); err != nil {
			t.Fatalf("%s: %v", cols[3], err)
		}
		b := &QueryBinder{params: ParamsFromQuery(strings.ReplaceAll(query, "+", "%2B")), bindErrors: map[string]error{}}
		b.Page(true)
		var got string
		switch mode {
		case "EQ":
			got = formatDates(b.LocalDate("birthDate"))
		case "BETWEEN":
			value := b.LocalDateRange("birthDate")
			got = formatDates(value[0], value[1])
		default:
			value := b.DateTimeRange("happenTime")
			got = formatDateTimes(value[0], value[1])
		}
		var goMsg string
		if err := b.Err(); err != nil {
			goMsg = err.(*exception.ServiceError).Msg
			got = "400"
		}
		if java.Code == 400 && got == "400" {
			if goMsg != java.Msg && !dateQueryKnownMessage[cols[1]+" "+query] {
				t.Errorf("%s %s %s：消息不同\nJava %s\nGo   %s", mode, cols[1], query, java.Msg, goMsg)
			}
			continue
		}
		if known, ok := dateQueryKnown[query]; ok {
			if got != known {
				t.Errorf("%s %s %s：已登记差异的 Go 结果应为 %s，得到 %s %s", mode, cols[1], query, known, got, goMsg)
			}
			continue
		}
		switch java.Code {
		case 0:
			raw := java.Data.BirthDate
			if mode == "BETWEEN_DT" {
				raw = java.Data.HappenTime
			}
			if want := javaDates(t, mode, raw); got != want {
				t.Errorf("%s %s %s：Java %s，Go %s %s", mode, cols[1], query, want, got, goMsg)
			}
		case 400:
			if got != "400" || goMsg != java.Msg {
				t.Errorf("%s %s %s：消息不同\nJava %s\nGo   %s（%s）", mode, cols[1], query, java.Msg, goMsg, got)
			}
		default:
			t.Errorf("%s %s %s：Java %d 没有登记", mode, cols[1], query, java.Code)
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != dateQueryCases {
		t.Fatalf("比对了 %d 行，应为 %d", cases, dateQueryCases)
	}
}

// dateBodyCases 同一探针里 BODY 的行数（三种 Accept-Language 各 38：Go r17 追加 18 条带符号年份，r18 追加 11 条 `+` 加
// 5 位以上的年份）。
const dateBodyCases = 3 * 38

// TestLocalDateBodyMatchesJava 同一探针的 BODY 行：saveReqVO.vm 的 `LocalDate birthDate` 经 @RequestBody（Jackson 2.21.4
// LocalDateDeserializer）读回。带符号年份不合法（月日不存在、`-0000`、超出 ±999999999、`+` 只带 4 位）与其它格式错误
// 同为 InvalidFormatException → 400「请求参数类型错误:{去掉空白后的原文}」；合法且在 1–9999 内的（`+02024-01-02`）两边
// 同为这一天；合法而超出 1–9999 的（Java 读回带符号或年份 0000）Java 接受，Go 按系统异常（已登记的差异，go/AGENTS.md
// 第 13 节）。
func TestLocalDateBodyMatchesJava(t *testing.T) {
	saved := TimeZone()
	defer SetTimeZone(saved)
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	SetTimeZone(shanghai)
	file, err := os.Open(filepath.Join("testdata", "date_query_java_probe.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	cases := 0
	for scanner.Scan() {
		cols := strings.SplitN(scanner.Text(), "\t", 4)
		if len(cols) != 4 || cols[0] != "BODY" {
			continue
		}
		cases++
		var java struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
			Data *struct {
				BirthDate *string `json:"birthDate"`
			} `json:"data"`
		}
		if err := json.Unmarshal([]byte(strings.TrimPrefix(cols[3], "200 ")), &java); err != nil {
			t.Fatalf("%s: %v", cols[3], err)
		}
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		err := DecodeJSON([]byte(cols[2]), &got)
		var coded *exception.ServiceError
		isCoded := errors.As(err, &coded)
		switch {
		case java.Code == 400:
			if !isCoded || coded.Msg != java.Msg {
				t.Errorf("%s %s：Java %s，Go %v", cols[1], cols[2], java.Msg, err)
			}
		case java.Code != 0:
			t.Errorf("%s %s：Java %d 没有登记", cols[1], cols[2], java.Code)
		case java.Data.BirthDate != nil && (strings.ContainsAny((*java.Data.BirthDate)[:1], "+-") ||
			strings.HasPrefix(*java.Data.BirthDate, "0000-")):
			if err == nil || isCoded {
				t.Errorf("%s %s：超出 1–9999 的年份应为系统异常，得到 %v %v", cols[1], cols[2], got.BirthDate.TimePtr(), err)
			}
		default:
			want, have := "null", "null"
			if java.Data.BirthDate != nil {
				want = *java.Data.BirthDate
			}
			if got.BirthDate != nil {
				have = got.BirthDate.TimePtr().Format(time.DateOnly)
			}
			if err != nil || have != want {
				t.Errorf("%s %s：Java %s，Go %s %v", cols[1], cols[2], want, have, err)
			}
		}
	}
	if err := scanner.Err(); err != nil {
		t.Fatal(err)
	}
	if cases != dateBodyCases {
		t.Fatalf("比对了 %d 行，应为 %d", cases, dateBodyCases)
	}
}

// TestLocalDateQueryZone 查询得到的日期是服务时区那一天的零点（与新增请求的 LocalDate 写库同一个取值），带空格的日期时间
// 只取日期。
func TestLocalDateQueryZone(t *testing.T) {
	saved := TimeZone()
	defer SetTimeZone(saved)
	for _, zone := range []string{"Asia/Shanghai", "UTC"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		SetTimeZone(loc)
		want := time.Date(2000, 1, 2, 0, 0, 0, 0, loc)
		eq, err := ParamsFromQuery("birthDate=2000-01-02").PropLocalDate("birthDate")
		if err != nil || !eq.Equal(want) || eq.Location() != loc {
			t.Fatalf("%s EQ：%v %v", zone, eq, err)
		}
		between, _, err := ParamsFromQuery("birthDate=2000-01-02 23:59:59,2000-01-02").PropLocalDateRange("birthDate")
		if err != nil || !between[0].Equal(want) || !between[1].Equal(want) || between[0].Location() != loc {
			t.Fatalf("%s BETWEEN：%v %v", zone, between, err)
		}
	}
}

// TestLocalDateQueryZoneTransitions 60afe45 复验：零点拨快（America/Havana 2024-03-10、Asia/Beirut 2024-03-31）、零点
// 拨回（Asia/Hebron 2021-10-29）与整天跳过（Pacific/Apia 2011-12-30）的那天，查询得到的 LocalDate 日期仍是这一天
// （生成代码按日期文本绑定，db.LocalDateValue；固定 Java MVC 保持这一天，两库 JDBC 实跑 [406,405]）。修订前取 time.Date
// 的零点：Go 1.27.4 对 Havana 2024-03-10 取前一晚 23:00-05:00，日期成了前一天；对 Beirut 2024-03-31 取当天
// 01:00+03:00（R1-DEEPSEEK-05 实测，同 go/AGENTS.md 第 13 节）。
func TestLocalDateQueryZoneTransitions(t *testing.T) {
	saved := TimeZone()
	defer SetTimeZone(saved)
	for _, c := range []struct{ zone, day string }{
		{"America/Havana", "2024-03-10"}, {"Asia/Beirut", "2024-03-31"}, {"Asia/Hebron", "2021-10-29"},
		{"Pacific/Apia", "2011-12-30"}, {"Asia/Shanghai", "2000-01-02"},
	} {
		loc, err := time.LoadLocation(c.zone)
		if err != nil {
			t.Fatal(err)
		}
		SetTimeZone(loc)
		eq, err := ParamsFromQuery("birthDate=" + c.day).PropLocalDate("birthDate")
		if err != nil || eq.Format(time.DateOnly) != c.day {
			t.Errorf("%s EQ：%v %v", c.zone, eq, err)
		}
		between, _, err := ParamsFromQuery("birthDate=" + c.day + "," + c.day + " 00:00:00").PropLocalDateRange("birthDate")
		if err != nil || between[0].Format(time.DateOnly) != c.day || between[1].Format(time.DateOnly) != c.day {
			t.Errorf("%s BETWEEN：%v %v", c.zone, between, err)
		}
	}
}

// TestDateTimeTrailingPoint 60afe45 复验：ISO 回退的秒后只有小数点（`appendFraction(NANO_OF_SECOND, 0, 9, true)` 最小 0 位）
// 为整秒，固定 Java 的生成 LocalDateTime[] 实跑 `2024-03-10T12:00:00.,…` 成功；空格分隔先按 `yyyy-MM-dd HH:mm:ss` 失败、
// ISO 也不认空格，Java 400，文案同 BETWEEN_DT 的逗号拆分行。修订前带 `T` 的写法 Go 也 400。
func TestDateTimeTrailingPoint(t *testing.T) {
	for _, c := range []struct {
		text  string
		ok    bool
		nanos int
	}{
		{"2024-03-10T12:00:00.", true, 0},
		{"2024-03-10t12:00:00.", true, 0},
		{"2024-03-10T12:00:00.5", true, 500000000},
		{"2024-03-10 12:00:00.", false, 0},
		{"2024-03-10T12:00.", false, 0},
		{"2024-03-10T12:00:00..", false, 0},
		{"2024-03-10T12:00:00.1234567890", false, 0},
	} {
		got, ok := ParseDateTime(c.text)
		if ok != c.ok || ok && (got.Format(time.DateTime) != "2024-03-10 12:00:00" || got.Nanosecond() != c.nanos) {
			t.Errorf("%s：%v %v", c.text, got, ok)
		}
	}
	value, _, err := ParamsFromQuery("happenTime=2024-03-10T12:00:00.,2024-03-10T12:00:00.").PropDateTimeRange("happenTime")
	if err != nil || formatDateTimes(value[0], value[1]) != "2024-03-10T12:00,2024-03-10T12:00" {
		t.Errorf("带 T：%v %v", value, err)
	}
	_, property, err := ParamsFromQuery("happenTime=2024-03-10%2012:00:00.,2024-03-10%2012:00:00.").PropDateTimeRange("happenTime")
	want := "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime[]' for property " +
		"'happenTime'; Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value " +
		"[2024-03-10 12:00:00.,2024-03-10 12:00:00.]"
	if err == nil || property != "happenTime" || !strings.HasSuffix(err.Error(), want) {
		t.Errorf("空格分隔应 400：%v", err)
	}
}

// dateRangeKnown testdata/date_range_java_probe.tsv 里已登记的差异（go/AGENTS.md 第 13 节）：BETWEEN_DT 合法而超出
// 1–9999 的带符号年份 Java 接受，Go 按格式错误。
var dateRangeKnown = map[string]bool{
	"BETWEEN_DT happenTime=%2B12000-01-02T12:00:00": true,
	"BETWEEN_DT happenTime=-0001-01-02T12:00:00":    true,
	"BETWEEN_DT happenTime=%2B00000-01-02T12:00:00": true,
}

// TestDateRangeMatchesJava 60afe45 复核的两项，期望来自 Java 基线 9be291b8 实跑（探针
// output/family-six-system-infra.PUzvG2/go/r22/java-date-probe，装配同 r18、服务时区 Asia/Shanghai，三种 Accept-Language
// 各 40 条，复制为 testdata/date_range_java_probe.tsv）：BETWEEN_DT 为生成的 `@Schema @DateTimeFormat LocalDateTime[]`，
// `+` 加 5 位以上、1–9999 内的年份在 `yyyy-MM-dd HH:mm:ss` 与 ISO 两种写法下都是这一年（r22 之前 Go 400），多个同名值的
// 回退把它当作 ISO；BETWEEN_D 为自定义 javaType=Date 的 `Date[]`（SimpleDateFormat 非宽松：没有 ISO 回退、位数不限、
// 秒之后的文本不看，目标类型 java.util.Date；r22 之前 Go 同 LocalDateTime[]）。Java 为 400 的行一律比较完整文案。
func TestDateRangeMatchesJava(t *testing.T) {
	saved := TimeZone()
	defer SetTimeZone(saved)
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	SetTimeZone(shanghai)
	data, err := os.ReadFile(filepath.Join("testdata", "date_range_java_probe.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSuffix(string(data), "\n"), "\n")
	if len(lines) != 3*2*40 {
		t.Fatalf("探针 %d 行，应为 240", len(lines))
	}
	for _, line := range lines {
		cols := strings.SplitN(line, "\t", 4)
		mode, query := cols[0], cols[2]
		var java struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
			Data *struct {
				HappenTime []*string `json:"happenTime"`
			} `json:"data"`
		}
		if err := json.Unmarshal([]byte(strings.TrimPrefix(cols[3], "200 ")), &java); err != nil {
			t.Fatalf("%s: %v", cols[3], err)
		}
		b := &QueryBinder{params: ParamsFromQuery(strings.ReplaceAll(query, "+", "%2B")), bindErrors: map[string]error{}}
		b.Page(true)
		var got string
		if mode == "BETWEEN_DT" {
			value := b.DateTimeRange("happenTime")
			got = formatDateTimes(value[0], value[1])
		} else {
			value := b.DateRange("happenTime")
			parts := []string{"null", "null"}
			for i, v := range value {
				if v != nil {
					parts[i] = v.In(shanghai).Format("2006-01-02 15:04:05.000")
				}
			}
			got = strings.Join(parts, ",")
		}
		var goMsg string
		if err := b.Err(); err != nil {
			goMsg = err.(*exception.ServiceError).Msg
			got = "400"
		}
		if dateRangeKnown[mode+" "+query] {
			if java.Code != 0 || got != "400" {
				t.Errorf("%s %s %s：已登记差异应为 Java 成功、Go 400，得到 Java %d、Go %s", mode, cols[1], query, java.Code, got)
			}
			continue
		}
		switch java.Code {
		case 0:
			want := []string{"null", "null"}
			for i := 0; i < len(java.Data.HappenTime) && i < 2; i++ {
				if java.Data.HappenTime[i] != nil {
					want[i] = *java.Data.HappenTime[i]
				}
			}
			if got != strings.Join(want, ",") {
				t.Errorf("%s %s %s：Java %v，Go %s %s", mode, cols[1], query, want, got, goMsg)
			}
		case 400:
			if got != "400" || goMsg != java.Msg {
				t.Errorf("%s %s %s：\nJava %s\nGo   %s（%s）", mode, cols[1], query, java.Msg, goMsg, got)
			}
		default:
			t.Errorf("%s %s %s：Java %d 没有登记", mode, cols[1], query, java.Code)
		}
	}
}

// formatDateTimes 照 Java LocalDateTime#toString：`yyyy-MM-ddTHH:mm`，秒或小数不为零时再带秒与小数。
func formatDateTimes(values ...*time.Time) string {
	parts := make([]string, len(values))
	for i, value := range values {
		parts[i] = "null"
		if value != nil {
			parts[i] = value.Format("2006-01-02T15:04")
			if value.Second() != 0 || value.Nanosecond() != 0 {
				parts[i] += value.Format(":05.999999999")
			}
		}
	}
	return strings.Join(parts, ",")
}

func formatDates(values ...*time.Time) string {
	parts := make([]string, len(values))
	for i, value := range values {
		parts[i] = "null"
		if value != nil {
			parts[i] = value.Format(time.DateOnly)
		}
	}
	return strings.Join(parts, ",")
}

// javaDates Java 响应的 birthDate：EQ 为日期或 null，BETWEEN 为数组（只比较 mapper 用到的前两个元素，不足补 null）。
func javaDates(t *testing.T, mode string, raw json.RawMessage) string {
	if mode == "EQ" {
		var value *string
		if err := json.Unmarshal(raw, &value); err != nil {
			t.Fatal(err)
		}
		if value == nil {
			return "null"
		}
		return *value
	}
	var values []*string
	if err := json.Unmarshal(raw, &values); err != nil {
		t.Fatal(err)
	}
	parts := []string{"null", "null"}
	for i := 0; i < len(values) && i < 2; i++ {
		if values[i] != nil {
			parts[i] = *values[i]
		}
	}
	return strings.Join(parts, ",")
}
