package web

import (
	"testing"

	"yudao-server-family/go/internal/framework/common/util/json"
)

type mapTarget struct {
	Params json.Value     `json:"templateParams"`
	Config map[string]any `json:"config"`
}

// TestDecodeMapFieldsMatchJackson `Map<String, Object>` 字段收到对象以外的值，期望文案来自 Jackson 2.21.4 实跑
// （output/go/notify-probe/result.jsonl）。json.Value 与 map[string]any 两种字段规则相同。
func TestDecodeMapFieldsMatchJackson(t *testing.T) {
	cases := []struct{ value, message string }{
		{`""`, "请求参数类型错误:"},
		{`"  "`, "请求参数类型错误:"},
		{`"\u0001\t"`, "请求参数类型错误:"},
		{`"x"`, "请求参数类型错误:%s"},
		{`" x "`, "请求参数类型错误:%s"},
		{`[]`, "请求参数类型错误:%s"},
		{`[1]`, "请求参数类型错误:%s"},
		{`1`, "请求参数类型错误:%s"},
		{`1.5`, "请求参数类型错误:%s"},
		{`true`, "请求参数类型错误:%s"},
	}
	for _, field := range []string{"templateParams", "config"} {
		for _, item := range cases {
			var target mapTarget
			err := DecodeJSON([]byte(`{"`+field+`":`+item.value+`}`), &target)
			want := item.message
			if want == "请求参数类型错误:%s" {
				want = "请求参数类型错误:" + field
			}
			if got := serviceMessage(err); got != want {
				t.Errorf("%s=%s: 得到 %v，期望 %s", field, item.value, err, want)
			}
		}
	}
	var target mapTarget
	body := `{"templateParams":{"b":1,"a":{"x":[1,2.50,null]},"b":"2"},"config":null}`
	if err := DecodeJSON([]byte(body), &target); err != nil {
		t.Fatal(err)
	}
	if got := target.Params.JSON(); got != `{"b":"2","a":{"x":[1,2.5,null]}}` {
		t.Fatalf("templateParams = %s", got)
	}
	if target.Config != nil {
		t.Fatalf("config = %v", target.Config)
	}
	if err := DecodeJSON([]byte(`{"templateParams":null}`), &target); err != nil || !target.Params.IsNull() {
		t.Fatalf("null: %v %v", target.Params.JSON(), err)
	}
}
