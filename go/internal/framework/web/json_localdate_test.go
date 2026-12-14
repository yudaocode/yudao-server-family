package web

import (
	"errors"
	"fmt"
	"reflect"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/exception"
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

// TestLocalDateBind 请求里的 LocalDate：数组照 Jackson LocalDateDeserializer（[年,月,日]，空数组为 null），标量的字符串
// 与整数沿用 LocalDateTime 的入口；都取服务时区的零点。错误分类见 TestLocalDateBindErrors。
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
			`{"birthDate":[2000,1,2]}`:            ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":[ 2024 , 2 , 29 ]}`:     ptrTime(time.Date(2024, 2, 29, 0, 0, 0, 0, loc)),
			`{"birthDate":[-5,1,2]}`:              ptrTime(time.Date(-5, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":[]}`:                    nil,
			`{"birthDate":null}`:                  nil,
			`{"birthDate":"2000-01-02"}`:          ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
			`{"birthDate":" "}`:                   nil,
			`{"birthDate":"946742400000"}`:        ptrTime(time.UnixMilli(946742400000).In(loc)),
			`{"birthDate":946742400000}`:          ptrTime(time.UnixMilli(946742400000).In(loc)),
			`{"birthDate":[2000,1,2],"name":"x"}`: ptrTime(time.Date(2000, 1, 2, 0, 0, 0, 0, loc)),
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
		// 标量字符串的解析失败沿用 LocalDateTime 的入口（Java 为 400，差异见 go/AGENTS.md 第 13 节）
		{`"2000-02-30"`, "", ""},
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

func ptrTime(t time.Time) *time.Time { return &t }
