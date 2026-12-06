package sms

import (
	"errors"
	"fmt"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/javajson"
	"yudao-server-family/go/internal/system/model"
)

func parseJSON(t *testing.T, text string) javajson.Value {
	t.Helper()
	value, err := javajson.Parse([]byte(text), 0)
	if err != nil {
		t.Fatalf("解析 %s：%v", text, err)
	}
	return value
}

func TestBuildTemplateParams(t *testing.T) {
	params := func(text string) *model.SmsTemplate {
		return &model.SmsTemplate{ID: 7, Code: "c", Params: &text}
	}
	// 按模板的参数名顺序取值，重复的参数名重复出现
	got, err := buildTemplateParams(params(`["b","a","b"]`), parseJSON(t, `{"a":1,"b":"x","c":null}`))
	if err != nil {
		t.Fatal(err)
	}
	var keys []string
	for _, item := range got {
		keys = append(keys, item.Key+"="+item.Value.JavaString())
	}
	if fmt.Sprint(keys) != "[b=x a=1 b=x]" {
		t.Fatalf("参数 %v", keys)
	}
	// 值为 null 或缺键：1_002_013_001
	for _, input := range []string{`{"a":1}`, `{"a":1,"b":null}`} {
		_, err = buildTemplateParams(params(`["a","b"]`), parseJSON(t, input))
		var service *exception.ServiceError
		if !errors.As(err, &service) || service.Code != 1_002_013_001 || service.Msg != "模板参数(b)缺失" {
			t.Fatalf("%s：%v", input, err)
		}
	}
	// templateParams 为 null：模板没有参数时照常，有参数时系统异常（Java 空指针）
	if got, err = buildTemplateParams(params(`[]`), javajson.Value{}); err != nil || len(got) != 0 {
		t.Fatalf("无参数：%v %v", got, err)
	}
	_, err = buildTemplateParams(params(`["a"]`), javajson.Value{})
	var service *exception.ServiceError
	if err == nil || errors.As(err, &service) {
		t.Fatalf("templateParams 为 null：%v", err)
	}
}

func TestSameDay(t *testing.T) {
	shanghai := time.FixedZone("CST", 8*3600)
	now := time.Date(2026, 12, 5, 0, 30, 0, 0, shanghai)
	if !sameDay(time.Date(2026, 12, 4, 16, 0, 0, 0, time.UTC), now) { // 上海 12-05 00:00
		t.Fatal("按 now 的时区比较日期")
	}
	if sameDay(time.Date(2026, 12, 4, 15, 59, 59, 0, time.UTC), now) {
		t.Fatal("上海 12-04 23:59:59 不是当天")
	}
}

func TestRootCauseMessage(t *testing.T) {
	wrapped := fmt.Errorf("外层：%w", illegalArgument("格式不正确"))
	if got := rootCauseMessage(wrapped); got != "IllegalArgumentException: 格式不正确" {
		t.Fatalf("%q", got)
	}
	if got := rootCauseMessage(errors.New("连接失败")); got != "连接失败" {
		t.Fatalf("%q", got)
	}
}
