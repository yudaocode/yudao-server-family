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

// TestLocalDateBind 请求里的 LocalDate：数组照 Jackson LocalDateDeserializer（[年,月,日]，空数组为 null，其余形状与
// 不存在的日期为非 InvalidFormatException 的错误，按系统异常），标量沿用 LocalDateTime 的入口；都取服务时区的零点。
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
		for _, body := range []string{
			`{"birthDate":[2000,1]}`, `{"birthDate":[2000,1,2,3]}`, `{"birthDate":[2000,2,30]}`,
			`{"birthDate":[2000,13,1]}`, `{"birthDate":[2000,0,1]}`, `{"birthDate":[2000,1,2.0]}`,
			`{"birthDate":[2000,1,2e0]}`, `{"birthDate":["2000",1,2]}`, `{"birthDate":["2000-01-02"]}`,
			`{"birthDate":[null]}`, `{"birthDate":[2000,1,null]}`, `{"birthDate":[2147483648,1,2]}`,
			`{"birthDate":[1000000000,1,2]}`, `{"birthDate":[[2000],1,2]}`, `{"birthDate":{"year":2000}}`,
			`{"birthDate":"2000-02-30"}`, `{"birthDate":[2000,1,2.5]}`, `{"birthDate":[null,1,2]}`,
			`{"birthDate":[2000,1,2,"x"]}`, `{"birthDate":[99999999999,1,2]}`, `{"birthDate":["a"]}`,
		} {
			var got req
			err := DecodeJSON([]byte(body), &got)
			var coded *exception.ServiceError
			if err == nil || errors.As(err, &coded) {
				t.Errorf("%s %s：应为系统异常，实际 %v", zone, body, err)
			}
		}
	}
}

func ptrTime(t time.Time) *time.Time { return &t }
