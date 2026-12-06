package notify

import (
	"errors"
	"reflect"
	"testing"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/javajson"
	"yudao-server-family/go/internal/framework/web"
)

// probeCase NotifyProbe 的一条实跑结果（probe_test.go 由 output/go/notify-probe/gen_test.py 生成）：
// result 为 ok、null（templateParams 为 null）或 Java 的错误文案；missing 是第一个缺失的参数名（空串表示没有缺失）。
type probeCase struct {
	content, body, result string
	params                []string
	missing               string
	formatted             string
	stored, response      string
	knownDouble           bool
}

// TestSendMatchesJava 站内信发送的各步与 Java 实跑对照：请求体里 templateParams 的读取与报错、模板内容的参数名、
// 参数缺失校验、StrUtil.format 的结果、写库的 JSON 与读回后响应的 JSON。
func TestSendMatchesJava(t *testing.T) {
	for _, item := range probeCases {
		var req struct {
			TemplateParams javajson.Value `json:"templateParams"`
		}
		err := web.DecodeJSON([]byte(item.body), &req)
		if params := ParseTemplateContentParams(item.content); !reflect.DeepEqual(params, item.params) {
			t.Errorf("%q params = %q, want %q", item.content, params, item.params)
		}
		switch item.result {
		case "ok", "null":
			if err != nil {
				t.Errorf("%s: %v", item.body, err)
				continue
			}
			if item.result == "null" {
				if !req.TemplateParams.IsNull() {
					t.Errorf("%s: 应为 null", item.body)
				}
				continue
			}
		default:
			var service *exception.ServiceError
			if !errors.As(err, &service) || service.Msg != item.result {
				t.Errorf("%s: 得到 %v，期望 %s", item.body, err, item.result)
			}
			continue
		}
		missing := ""
		for _, key := range item.params {
			if req.TemplateParams.Get(key).IsNull() {
				missing = key
				break
			}
		}
		if missing != item.missing {
			t.Errorf("%s missing = %q, want %q", item.body, missing, item.missing)
		}
		if item.knownDouble {
			continue
		}
		if got := FormatContent(item.content, req.TemplateParams); got != item.formatted {
			t.Errorf("%s formatted = %q, want %q", item.body, got, item.formatted)
		}
		stored := req.TemplateParams.JSON()
		if stored != item.stored {
			t.Errorf("%s stored = %s, want %s", item.body, stored, item.stored)
		}
		readBack, err := decodeTemplateParams(&stored)
		if err != nil || readBack.JSON() != item.response {
			t.Errorf("%s response = %s, want %s（%v）", item.body, readBack.JSON(), item.response, err)
		}
	}
}

func TestParamsColumn(t *testing.T) {
	text := encodeParams([]string{"a", "b\"c", " \t"})
	if text != "[\"a\",\"b\\\"c\",\" \\t\"]" {
		t.Fatalf("encodeParams = %s", text)
	}
	params, err := decodeParams(&text)
	if err != nil || !reflect.DeepEqual(params, []string{"a", "b\"c", " \t"}) {
		t.Fatalf("decodeParams = %q %v", params, err)
	}
	for _, blank := range []string{"", "  "} {
		if params, err := decodeParams(&blank); params != nil || err != nil {
			t.Fatalf("blank = %q %v", params, err)
		}
	}
	if empty := encodeParams([]string{}); empty != "[]" {
		t.Fatalf("empty = %s", empty)
	}
	bad := `[1]`
	if _, err := decodeParams(&bad); err == nil {
		t.Fatal("非字符串成员应报错")
	}
}
