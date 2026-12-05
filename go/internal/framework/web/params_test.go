package web

import (
	"net/url"
	"testing"

	"yudao-server-family/go/internal/framework/exception"
)

// 期望文案来自 Spring 6.2.19 RequestParamMethodArgumentResolver 实跑（output/go/spring-probe/result-resolver*.log）。
func TestRequestParamMismatchMessages(t *testing.T) {
	const prefix = "请求参数类型错误:Method parameter "
	cases := []struct {
		query string
		call  func(Params) error
		want  string
	}{
		{"id=abc", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"abc\""},
		{"id=+1+2x+", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"12x\""},
		{"id=0x1g", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"1g\" under radix 16"},
		{"id=-0x", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"-\" under radix 16"},
		{"id=0x-1", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; Sign character in wrong position"},
		{"id=x+y&id=1", requiredLong("id"), "'id': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Long'; For input string: \"xy,1\""},
		{"ids=1,x+y,2", requiredLongList("ids"), "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: \"1,xy,2\""},
		{"ids=+0x1,+0x-2", requiredLongList("ids"), "'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: \"1,0x-2\" under radix 16"},
		{"ids=1&ids=x+y", requiredLongList("ids"), "'ids': Failed to convert value of type 'java.lang.String[]' to required type 'java.util.List'; For input string: \"xy\""},
		{"ids=1,2&ids=3", requiredLongList("ids"), "'ids': Failed to convert value of type 'java.lang.String[]' to required type 'java.util.List'; For input string: \"1,2\""},
		{"flag=+Maybe+", optionalBool("flag"), "'flag': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value [ Maybe ]"},
		{"flag=maybe&flag=true", optionalBool("flag"), "'flag': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Boolean'; Invalid boolean value [maybe,true]"},
	}
	for _, item := range cases {
		query, err := url.ParseQuery(item.query)
		if err != nil {
			t.Fatal(err)
		}
		got := item.call(Params{query: query})
		serviceErr, ok := got.(*exception.ServiceError)
		if !ok || serviceErr.Code != 400 || serviceErr.Msg != prefix+item.want {
			t.Errorf("%s:\n got  %v\n want %s", item.query, got, prefix+item.want)
		}
	}

	// 合法值：多个值取第一个；空段得到 null 成员
	query, _ := url.ParseQuery("id=1&id=x&ids=1,,2&flag=true&flag=maybe")
	params := Params{query: query}
	if id, err := params.RequiredLong("id"); err != nil || id != 1 {
		t.Errorf("id: %v %v", id, err)
	}
	if ids, err := params.RequiredLongList("ids"); err != nil || len(ids.Values) != 2 || ids.NullAt != 1 ||
		len(ids.BeforeNull()) != 1 {
		t.Errorf("ids: %v %v", ids, err)
	}
	if flag, err := params.OptionalBool("flag"); err != nil || flag == nil || !*flag {
		t.Errorf("flag: %v %v", flag, err)
	}
}

func requiredLong(name string) func(Params) error {
	return func(p Params) error { _, err := p.RequiredLong(name); return err }
}

func requiredLongList(name string) func(Params) error {
	return func(p Params) error { _, err := p.RequiredLongList(name); return err }
}

func optionalBool(name string) func(Params) error {
	return func(p Params) error { _, err := p.OptionalBool(name); return err }
}
