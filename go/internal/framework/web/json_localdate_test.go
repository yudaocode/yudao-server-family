package web

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
)

func TestLocalDateMarshal(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		value time.Time
		want  string
	}{
		// PostgreSQL DATE：pgx 读成 UTC 零点；MySQL DATE：按连接时区读成零点。都取本身的年月日
		{time.Date(2000, 1, 2, 0, 0, 0, 0, time.UTC), "[2000,1,2]"},
		{time.Date(2000, 1, 2, 0, 0, 0, 0, shanghai), "[2000,1,2]"},
		{time.Date(2024, 12, 31, 0, 0, 0, 0, time.UTC), "[2024,12,31]"},
		{time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC), "[1,1,1]"},
	} {
		got, err := Marshal(struct {
			BirthDate *LocalDate `json:"birthDate"`
		}{LocalDatePtr(&c.value)})
		if err != nil {
			t.Fatal(err)
		}
		if string(got) != `{"birthDate":`+c.want+`}` {
			t.Errorf("%v: %s，应为 %s", c.value, got, c.want)
		}
	}
	got, err := Marshal(struct {
		BirthDate *LocalDate `json:"birthDate"`
	}{LocalDatePtr(nil)})
	if err != nil || string(got) != `{"birthDate":null}` {
		t.Fatalf("null：%s %v", got, err)
	}
}

// TestLocalDateBind 请求里的 LocalDate：数组照 Jackson LocalDateDeserializer（[年,月,日]，空数组为 null），字符串照它的
// 字符串分支（TestLocalDateStringMatchesJava 逐条对照），JSON 整数按毫秒时间戳取服务时区的那一天；都是服务时区的零点。
// 错误分类见 TestLocalDateBindErrors。
func TestLocalDateBind(t *testing.T) {
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	for _, zone := range []string{"Asia/Shanghai", "UTC"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		SetTimeZone(loc)
		type req struct {
			BirthDate *LocalDate `json:"birthDate"`
			Name      *string    `json:"name"`
		}
		for body, want := range map[string]*time.Time{
			`{"birthDate":[2000,1,2]}`:             ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":[ 2024 , 2 , 29 ]}`:      ptrTime(time.Date(2024, 2, 29, 0, 0, 0, 0, loc)),
			`{"birthDate":[-5,1,2]}`:               ptrTime(time.Date(-5, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":[]}`:                     nil,
			`{"birthDate":null}`:                   nil,
			`{"birthDate":"2000-01-02"}`:           ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":" "}`:                    nil,
			`{"birthDate":946742400000}`:           midnight(time.UnixMilli(946742400000).In(loc)),
			`{"birthDate":946742400123}`:           midnight(time.UnixMilli(946742400123).In(loc)),
			`{"birthDate":"2000-01-02T23:00:00Z"}`: ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":"2000-01-02T10:20:30"}`:  ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":[2000,1,2],"name":"x"}`:  ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
		} {
			var got req
			if err := DecodeJSON([]byte(body), &got); err != nil {
				t.Fatalf("%s %s：%v", zone, body, err)
			}
			if !reflect.DeepEqual(got.BirthDate.TimePtr(), want) {
				t.Errorf("%s %s：%v，应为 %v", zone, body, got.BirthDate.TimePtr(), want)
			}
			if want != nil {
				encoded, _ := Marshal(got.BirthDate)
				y, m, d := want.Date()
				if string(encoded) != fmt.Sprintf("[%d,%d,%d]", y, int(m), d) {
					t.Errorf("%s %s：回写 %s", zone, body, encoded)
				}
			}
		}
	}
}

// TestLocalDateBindErrors 请求里 LocalDate 的错误分类。Java 基线 9be291b8 GlobalExceptionHandler.java:197–205：
// HttpMessageNotReadableException 的原因是 MismatchedInputException 时为 400「请求参数类型错误:字段路径」，其余
// JsonMappingException 走 defaultExceptionHandler（系统异常）。「探针」一列是 Jackson 2.21.4 LocalDateDeserializer
// 实跑的异常（Node.js 车道 nodejs/src/framework/web/testdata/local-date-java-probe.tsv 的 DESER 行，括号里是行号）；
// 没有标行号的按同一段源码（首个记号不是整数、nextIntValue(-1)、末尾须为 END_ARRAY）推得，未单独实跑。
func TestLocalDateBindErrors(t *testing.T) {
	const bad = "请求参数类型错误:birthDate"
	for _, c := range []struct {
		value string
		want  string // bad 为 400；空串为系统异常
		probe string
	}{
		// 首个记号不是整数：Unexpected token (...) within Array, expected VALUE_NUMBER_INT
		{`["2000","1","2"]`, bad, "MismatchedInputException（28）"},
		{`["a"]`, bad, "MismatchedInputException（77）"},
		{`[null,1,2]`, bad, "MismatchedInputException（79）"},
		{`[[2000],1,2]`, bad, "MismatchedInputException（81）"},
		{`["2000-01-02"]`, bad, ""},
		{`[null]`, bad, ""},
		{`[2000.0,1,2]`, bad, ""},
		{`[true,1,2]`, bad, ""},
		{`[{},1,2]`, bad, ""},
		// 读完 day 后下一个记号不是 END_ARRAY：Expected array to end
		{`[2000,1,2,3]`, bad, "MismatchedInputException（25）"},
		{`[2000,1]`, bad, "MismatchedInputException（26，读到 END_OBJECT）"},
		{`[2000,1,2,"x"]`, bad, "MismatchedInputException（83）"},
		{`[2000]`, bad, ""},
		{`[2000,2,30,1]`, bad, ""}, // 多一项先于日期校验
		{`[2000,13,1,5]`, bad, ""},
		{`[2000,1,[2]]`, bad, ""}, // day 读到 START_ARRAY（-1），下一个是 2
		{`[2000,1,{}]`, bad, ""},  // day 读到 START_OBJECT，下一个是 END_OBJECT
		{`[2000,[],5]`, bad, ""},
		{`[2000,{"a":1},2]`, bad, ""},
		// 标量里不是字符串、整数、null 的：Expected array or string
		{`10958.5`, bad, "MismatchedInputException（22）"},
		{`1e4`, bad, "MismatchedInputException（66）"},
		{`true`, bad, "MismatchedInputException（30）"},
		{`{}`, bad, "MismatchedInputException（31）"},
		{`{"year":2000}`, bad, ""},
		// 日期不存在：LocalDate.of 的 DateTimeException
		{`[2000,13,1]`, "", "JsonMappingException（75）"},
		{`[2000,2,30]`, "", "JsonMappingException（76）"},
		{`[2000,1,2.5]`, "", "JsonMappingException（78，day 为 -1）"},
		{`[2000,1,null]`, "", "JsonMappingException（80，day 为 -1）"},
		{`[2000,0,1]`, "", ""},
		{`[2000,1,2.0]`, "", ""},
		{`[2000,1,2e0]`, "", ""},
		{`[1000000000,1,2]`, "", ""},
		{`[2000,[]]`, "", ""},  // month、day 读到内层 START_ARRAY、END_ARRAY，再读到外层 END_ARRAY
		{`[2000,[1]]`, "", ""}, // month -1、day 1，再读到内层 END_ARRAY
		{`[2000,{}]`, "", ""},
		{`[2000,1,[]]`, "", ""},
		// 超出 int：InputCoercionException
		{`[99999999999,1,2]`, "", "JsonMappingException（82）"},
		{`[2147483648,1,2]`, "", ""},
		{`[2000,99999999999,2]`, "", ""},
		{`[2000,[99999999999]]`, "", ""},    // day 读到内层的越界整数
		{`[2000,[1,99999999999]]`, bad, ""}, // 越界整数是第四个记号，只比较是否 END_ARRAY、不取值
		// 标量字符串不合法：InvalidFormatException，400「请求参数类型错误:{去掉空白后的原文}」
		{`"2000-02-30"`, "请求参数类型错误:2000-02-30", "InvalidFormatException（35）"},
		{`"946742400000"`, "请求参数类型错误:946742400000", "InvalidFormatException（23 为 \"10958\"）"},
		{`" 2000-1-2 "`, "请求参数类型错误:2000-1-2", "InvalidFormatException（59）"},
		// 带符号的年份 Java 接受，Go 按系统异常（go/AGENTS.md 第 13 节）
		{`"-0001-01-01"`, "", "Java 接受（34）"},
		{`"+12000-01-02"`, "", "Java 接受（32）"},
	} {
		for _, body := range []string{
			`{"birthDate":` + c.value + `}`,
			`{"birthDate":` + c.value + `,"name":"x"}`,
		} {
			var got struct {
				BirthDate *LocalDate `json:"birthDate"`
				Name      *string    `json:"name"`
			}
			err := DecodeJSON([]byte(body), &got)
			var coded *exception.ServiceError
			switch {
			case err == nil:
				t.Errorf("%s：应失败（探针 %s）", body, c.probe)
			case c.want != "":
				if !errors.As(err, &coded) || coded.Code != exception.BadRequest.Code || coded.Msg != c.want {
					t.Errorf("%s：%v，应为 400「%s」（探针 %s）", body, err, c.want, c.probe)
				}
			case errors.As(err, &coded):
				t.Errorf("%s：%v，应为系统异常（探针 %s）", body, err, c.probe)
			}
		}
	}
	// 嵌套对象里的字段路径带上外层（GlobalExceptionHandler#getJsonPath）
	var nested struct {
		BirthDate *LocalDate `json:"birthDate"`
	}
	err := DecodeNestedJSON([]byte(`{"birthDate":["a"]}`), &nested, "item")
	var coded *exception.ServiceError
	if !errors.As(err, &coded) || coded.Msg != "请求参数类型错误:item.birthDate" {
		t.Errorf("嵌套路径：%v", err)
	}
}

// TestLocalDateWithoutMidnight 服务时区跳过整天时（Pacific/Apia 在 2011-12-29 之后直接到 12-31），该日没有当地零点：
// 数组与字符串都按日期不存在（系统异常，Java 的 LocalDate 接受，go/AGENTS.md 第 13 节），不挪到相邻的日期；前后两天照常。
func TestLocalDateWithoutMidnight(t *testing.T) {
	apia, err := time.LoadLocation("Pacific/Apia")
	if err != nil {
		t.Skip("本机没有 Pacific/Apia 时区数据：", err)
	}
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	SetTimeZone(apia)
	for _, value := range []string{`[2011,12,30]`, `"2011-12-30"`, `"2011-12-30T12:00:00"`} {
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got)
		var coded *exception.ServiceError
		if err == nil || errors.As(err, &coded) {
			t.Errorf("%s：%v %v，应为系统异常", value, got.BirthDate.TimePtr(), err)
		}
	}
	for value, want := range map[string]string{`"2011-12-29"`: "2011-12-29", `"2011-12-31"`: "2011-12-31", `[2011,12,31]`: "2011-12-31"} {
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		if err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got); err != nil || got.BirthDate.TimePtr().Format(time.DateOnly) != want {
			t.Errorf("%s：%v %v，应为 %s", value, got.BirthDate.TimePtr(), err, want)
		}
	}
}

// TestLocalDateMidnightDST 服务时区在零点拨快（America/Havana 2024-03-10、Asia/Beirut 2024-03-31，当地 00:00 直接到
// 01:00）：该日的字符串、数组、带 T 的字符串与当天的毫秒时间戳都绑定为这一天（java.time atStartOfDay：跳变后的首个时刻
// 01:00），不落到前一晚（修订前字符串与数组为系统异常，毫秒时间戳写成前一天）；前后两天仍是零点。
func TestLocalDateMidnightDST(t *testing.T) {
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	for zone, day := range map[string]string{"America/Havana": "2024-03-10", "Asia/Beirut": "2024-03-31"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Skip("本机没有时区数据：", err)
		}
		SetTimeZone(loc)
		date, _ := time.Parse(time.DateOnly, day)
		year, month, dom := date.Date()
		noon := time.Date(year, month, dom, 12, 0, 0, 0, loc).UnixMilli()
		for _, value := range []string{`"` + day + `"`, fmt.Sprintf("[%d,%d,%d]", year, month, dom),
			`" ` + day + `T00:30:00 "`, `"` + day + `T12:00:00Z"`, strconv.FormatInt(noon, 10)} {
			var got struct {
				BirthDate *LocalDate `json:"birthDate"`
			}
			err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got)
			if err != nil || got.BirthDate == nil {
				t.Errorf("%s %s：%v", zone, value, err)
				continue
			}
			at := got.BirthDate.TimePtr()
			if at.Format(time.DateOnly) != day || at.Hour() != 1 || at.Minute() != 0 || at.Location() != loc {
				t.Errorf("%s %s：%v，应为 %s 01:00", zone, value, at, day)
			}
		}
		for _, other := range []time.Time{date.AddDate(0, 0, -1), date.AddDate(0, 0, 1)} {
			text := other.Format(time.DateOnly)
			var got struct {
				BirthDate *LocalDate `json:"birthDate"`
			}
			if err := DecodeJSON([]byte(`{"birthDate":"`+text+`"}`), &got); err != nil ||
				!got.BirthDate.TimePtr().Equal(time.Date(other.Year(), other.Month(), other.Day(), 0, 0, 0, 0, loc)) {
				t.Errorf("%s %s：%v %v，应为零点", zone, text, got.BirthDate.TimePtr(), err)
			}
		}
	}
}

// TestStartOfDay 时区的一天开始时刻：通常是零点；零点落在跳变间隙里取跳变后的首个时刻；整天被跳过时没有这一天。
func TestStartOfDay(t *testing.T) {
	load := func(name string) *time.Location {
		loc, err := time.LoadLocation(name)
		if err != nil {
			t.Skip("本机没有时区数据：", err)
		}
		return loc
	}
	havana, beirut, apia, hebron := load("America/Havana"), load("Asia/Beirut"), load("Pacific/Apia"), load("Asia/Hebron")
	for _, c := range []struct {
		loc   *time.Location
		year  int
		month time.Month
		day   int
		want  string
		ok    bool
	}{
		{time.UTC, 2000, 1, 2, "2000-01-02T00:00:00Z", true},
		{havana, 2024, 3, 9, "2024-03-09T00:00:00-05:00", true},
		{havana, 2024, 3, 10, "2024-03-10T01:00:00-04:00", true},
		{havana, 2024, 11, 3, "2024-11-03T00:00:00-04:00", true}, // 01:00 拨回 00:00，零点出现两次，取较早的（同 atStartOfDay）
		{beirut, 2024, 3, 31, "2024-03-31T01:00:00+03:00", true},
		{beirut, 2024, 10, 27, "2024-10-27T00:00:00+02:00", true}, // 零点拨回前一晚 23:00，当天零点只出现一次
		{apia, 2011, 12, 29, "2011-12-29T00:00:00-10:00", true},
		{apia, 2011, 12, 30, "", false},
		{apia, 2011, 12, 31, "2011-12-31T00:00:00+14:00", true},
		// 01:00 +03:00 拨回 00:00 +02:00，零点出现两次：取较早的 +03:00（Java 实跑，e642dfc 之前 Go 为 +02:00）
		{hebron, 2021, 10, 29, "2021-10-29T00:00:00+03:00", true},
		{hebron, 2021, 10, 28, "2021-10-28T00:00:00+03:00", true},
		{hebron, 2021, 10, 30, "2021-10-30T00:00:00+02:00", true},
	} {
		got, ok := startOfDay(c.year, c.month, c.day, c.loc)
		if ok != c.ok || (ok && got.Format(time.RFC3339) != c.want) {
			t.Errorf("%s %d-%d-%d：%s %v，应为 %s %v", c.loc, c.year, c.month, c.day, got.Format(time.RFC3339), ok, c.want, c.ok)
		}
	}
}

// TestLocalDateMidnightOverlap 服务时区在零点拨回（Asia/Hebron 2021-10-29：01:00 +03:00 拨回 00:00 +02:00，零点出现
// 两次）：字符串、数组、带 Z 的字符串与当天的毫秒时间戳都取较早的零点 +03:00（java.time atStartOfDay，固定 Java 实跑回执
// output/family-six-system-infra.PUzvG2/dec15-go-e642-independent-date.r_csih7k/java-date.log；e642dfc 四种都为 +02:00）。
// 两个时刻在服务时区的墙上时间都是 2021-10-29 00:00，写入 DATE 列的值相同（两库实测见 test_infra_codegen_generated.py
// 的 TestGeneratedHTTP），差别只在时刻本身。
func TestLocalDateMidnightOverlap(t *testing.T) {
	hebron, err := time.LoadLocation("Asia/Hebron")
	if err != nil {
		t.Skip("本机没有 Asia/Hebron 时区数据：", err)
	}
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	SetTimeZone(hebron)
	noon := time.Date(2021, 10, 29, 12, 0, 0, 0, hebron).UnixMilli()
	for _, value := range []string{`"2021-10-29"`, `[2021,10,29]`, `"2021-10-29T00:00:00Z"`, strconv.FormatInt(noon, 10)} {
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		if err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got); err != nil || got.BirthDate == nil {
			t.Fatalf("%s：%v", value, err)
		}
		at := got.BirthDate.TimePtr()
		if at.Format(time.RFC3339) != "2021-10-29T00:00:00+03:00" {
			t.Errorf("%s：%s，应为 2021-10-29T00:00:00+03:00", value, at.Format(time.RFC3339))
		}
		if old := time.Date(2021, 10, 29, 0, 0, 0, 0, hebron); old.Equal(*at) || old.Format(time.DateTime) != at.Format(time.DateTime) {
			t.Errorf("%s：time.Date 的 %s 与 %s 应是同一墙上时间的两个时刻", value, old.Format(time.RFC3339), at.Format(time.RFC3339))
		}
	}
}

// TestLocalDatePlusYear `+` 加 5 位以上、在 1–9999 内的年份（ISO_LOCAL_DATE 的 EXCEEDS_PAD）即这一年的普通日期，同 Java
// 实跑（testdata/date_query_java_probe.tsv 的 r18 行；e642dfc 之前请求体为系统异常、查询为 400）；`+` 只带 4 位为 400，
// 超出 1–9999 的请求体为系统异常、查询为 400（go/AGENTS.md 第 13 节）。
func TestLocalDatePlusYear(t *testing.T) {
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	SetTimeZone(time.UTC)
	for value, want := range map[string]string{`"+02024-01-02"`: "2024-01-02", `"+002024-02-29"`: "2024-02-29",
		`" +09999-12-31 "`: "9999-12-31", `"+00001-01-01"`: "0001-01-01"} {
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		if err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got); err != nil || got.BirthDate.TimePtr().Format(time.DateOnly) != want {
			t.Errorf("%s：%v %v，应为 %s", value, got.BirthDate.TimePtr(), err, want)
		}
	}
	for _, value := range []string{`"+00000-01-01"`, `"+10000-01-01"`} {
		var got struct {
			BirthDate *LocalDate `json:"birthDate"`
		}
		err := DecodeJSON([]byte(`{"birthDate":`+value+`}`), &got)
		var coded *exception.ServiceError
		if err == nil || errors.As(err, &coded) {
			t.Errorf("%s：%v %v，应为系统异常", value, got.BirthDate.TimePtr(), err)
		}
	}
	for query, want := range map[string]string{"birthDate=%2B02024-01-02": "2024-01-02", "birthDate=%2B2024-01-02": "",
		"birthDate=%2B10000-01-02": "", "birthDate=%2B00000-01-02": ""} {
		got, err := ParamsFromQuery(query).PropLocalDate("birthDate")
		if want == "" {
			if err == nil {
				t.Errorf("%s：%v，应为 400", query, got)
			}
		} else if err != nil || got.Format(time.DateOnly) != want {
			t.Errorf("%s：%v %v，应为 %s", query, got, err, want)
		}
	}
}

func ptrTime(t time.Time) *time.Time { return &t }

// midnight t 所在那一天在服务时区的零点。
func midnight(t time.Time) *time.Time {
	year, month, day := t.Date()
	return ptrTime(time.Date(year, month, day, 0, 0, 0, 0, TimeZone()))
}

// TestLocalDateStringMatchesJava 标量 LocalDate 逐条对照 Jackson 2.21.4 LocalDateDeserializer 实跑的探针
// （testdata/local_date_java_probe.tsv 的 DESER 行，复制自 Node.js 车道 c5323d9 的 local-date-java-probe.tsv；第 2 列
// 是 JSON 值，第 3、4 列是 Java 的结果或异常）。按异常类型对应 GlobalExceptionHandler：InvalidFormatException 为 400
// 「请求参数类型错误:{值}」，其余 MismatchedInputException 为 400「请求参数类型错误:{字段路径}」，其余
// JsonMappingException 为系统异常。已知差异（go/AGENTS.md 第 13 节）：JSON 整数 Java 为纪元日、Go 为毫秒时间戳；带符号
// 年份 Java 接受、Go 为系统异常。
func TestLocalDateStringMatchesJava(t *testing.T) {
	saved := TimeZone()
	t.Cleanup(func() { SetTimeZone(saved) })
	file, err := os.Open("testdata/local_date_java_probe.tsv")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	type row struct {
		line                    int
		value, outcome, javaOut string
	}
	var rows []row
	scanner := bufio.NewScanner(file)
	for line := 1; scanner.Scan(); line++ {
		cols := strings.Split(scanner.Text(), "\t")
		if cols[0] == "DESER" {
			rows = append(rows, row{line, cols[1], cols[2], strings.TrimSpace(cols[3])})
		}
	}
	if err := scanner.Err(); err != nil || len(rows) != 81 {
		t.Fatalf("DESER 行 %d 条，%v", len(rows), err)
	}
	integer := regexp.MustCompile(`^-?[0-9]+$`)
	invalidValue := regexp.MustCompile(`^InvalidFormatException: Cannot deserialize value of type ` + "`java.time.LocalDate`" + ` from String "(.*?)": `)
	differences := 0
	for _, zone := range []string{"Asia/Shanghai", "UTC"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		SetTimeZone(loc)
		for _, r := range rows {
			var got struct {
				BirthDate *LocalDate `json:"birthDate"`
			}
			err := DecodeJSON([]byte(`{"birthDate":`+r.value+`}`), &got)
			var coded *exception.ServiceError
			isCoded := errors.As(err, &coded)
			// want：日期文本、"null"、400 文案，或 "" 表示系统异常
			want := r.javaOut
			switch {
			case integer.MatchString(r.value) && !strings.Contains(r.javaOut, "out of range of long"):
				var millis int64
				fmt.Sscan(r.value, &millis)
				want = midnight(time.UnixMilli(millis).In(loc)).Format(time.DateOnly)
				differences++
			case r.outcome == "OK" && (strings.HasPrefix(want, "+") || strings.HasPrefix(want, "-")):
				want = ""
				differences++
			case r.outcome == "ERR" && strings.HasPrefix(want, "InvalidFormatException"):
				match := invalidValue.FindStringSubmatch(want)
				if match == nil {
					t.Fatalf("第 %d 行：无法取出值 %s", r.line, want)
				}
				want = "请求参数类型错误:" + match[1]
			case r.outcome == "ERR" && strings.HasPrefix(want, "MismatchedInputException"):
				want = "请求参数类型错误:birthDate"
			case r.outcome == "ERR":
				want = ""
			}
			var actual string
			switch {
			case err == nil && got.BirthDate == nil:
				actual = "null"
			case err == nil:
				value := time.Time(*got.BirthDate)
				if value.Location() != loc || value.Hour() != 0 || value.Minute() != 0 || value.Second() != 0 || value.Nanosecond() != 0 {
					t.Errorf("%s 第 %d 行 %s：%v 不是服务时区的零点", zone, r.line, r.value, value)
				}
				actual = value.Format(time.DateOnly)
			case isCoded && coded.Code == exception.BadRequest.Code:
				actual = coded.Msg
			case isCoded:
				actual = fmt.Sprintf("业务码 %d", coded.Code)
			}
			if actual != want {
				t.Errorf("%s 第 %d 行 %s：Go %q，应为 %q（Java %s %s）", zone, r.line, r.value, actual, want, r.outcome, r.javaOut)
			}
		}
	}
	// 每个时区：JSON 整数 11 行（不含超出 long 的第 68 行）+ 带符号年份 2 行（第 32、34 行）
	if differences != 2*13 {
		t.Errorf("已知差异 %d 条", differences)
	}
}
