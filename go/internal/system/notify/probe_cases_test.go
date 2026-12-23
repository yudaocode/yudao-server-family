package notify

import (
	"context"
	"errors"
	"reflect"
	"testing"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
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
			TemplateParams json.Value `json:"templateParams"`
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
	text := EncodeParams([]string{"a", "b\"c", " \t"})
	if text != "[\"a\",\"b\\\"c\",\" \\t\"]" {
		t.Fatalf("EncodeParams = %s", text)
	}
	if empty := EncodeParams([]string{}); empty != "[]" {
		t.Fatalf("empty = %s", empty)
	}
	// 读取按 Jackson List<String>（output/go/jackson-list-string.Dz7pEG）：数字取原文、布尔转文本、null 保留，对象与数组报错；
	// 空白按 Character.isWhitespace（U+001C 算空白，U+00A0 不算）
	cases := []struct{ column, want string }{
		{text, `["a","b\"c"," \t"]`},
		{`[1,true,null]`, `["1","true",null]`},
		{`[1.0,false,"x"]`, `["1.0","false","x"]`},
		{` [ 1E5 , -0 ,12345678901234567890] `, `["1E5","-0","12345678901234567890"]`},
		{`[]`, `[]`},
		{`null`, `null`},
		{"", `null`},
		{"  \t\n", `null`},
		{"\u001c", `null`},
		{`[{}]`, "error"},
		{`[[1]]`, "error"},
		{`{"a":1}`, "error"},
		{"\u00a0", "error"},
		// 第一个根值之后的文本与第二个根值忽略（Jackson 2.21.4 实跑）
		{`["a"] ignored`, `["a"]`},
		{`["a"] ["b"]`, `["a"]`},
		{`[7, true, null] trailing`, `["7","true",null]`},
		{`[1.50]{`, `["1.50"]`},
		{`null x`, `null`},
		{`[{}] ["a"]`, "error"},
	}
	for _, item := range cases {
		column := item.column
		params, err := DecodeParams(&column)
		got := "error"
		if err == nil {
			body, _ := ParamList(params).MarshalJSON()
			got = string(body)
		}
		if got != item.want {
			t.Errorf("DecodeParams(%q) = %s，期望 %s", item.column, got, item.want)
		}
	}
}

// 按编码查模板是 selectOne：多行时按系统异常，创建、修改查重与发送都一样。
func TestTemplateCodeRejectsDuplicateRows(t *testing.T) {
	ctx := context.Background()
	many, one := NewService(dbtest.WithIDs(t, 1, 2)), NewService(dbtest.WithIDs(t, 1))
	for _, id := range []*int64{nil, new(int64(1))} {
		if err := many.validateCodeDuplicate(ctx, id, "c"); !errors.Is(err, db.ErrTooManyResults) {
			t.Errorf("查重遇到多行应按系统异常，得到 %v", err)
		}
	}
	if err := one.validateCodeDuplicate(ctx, new(int64(1)), "c"); err != nil {
		t.Errorf("只有自己一行时应通过，得到 %v", err)
	}
	var business *exception.ServiceError
	if err := one.validateCodeDuplicate(ctx, nil, "c"); !errors.As(err, &business) {
		t.Errorf("编码已存在应报业务错误，得到 %v", err)
	}
	if found, err := many.templateByCode(ctx, "c"); err == nil || errors.As(err, &business) {
		t.Errorf("发送遇到多行应按系统异常，得到 %v %v", found, err)
	}
}

// 启用的模板里有 params 畸形的行时，精简列表按系统异常（Java 实跑：output/opus56-go/bus-probe）。
func TestNotifyTemplateListRejectsBadParams(t *testing.T) {
	for params, ok := range map[string]bool{`["a"]`: true, `[{}]`: false} {
		gdb := dbtest.WithIDs(t, 1)
		if err := gdb.Callback().Query().After("gorm:query").Register("params", func(tx *gorm.DB) {
			(*tx.Statement.Dest.(*[]model.NotifyTemplate))[0].Params = &params
		}); err != nil {
			t.Fatal(err)
		}
		rows, err := (&Service{db: gdb}).GetNotifyTemplateListByStatus(context.Background(), 0)
		if (err == nil) != ok || ok && len(rows) != 1 {
			t.Errorf("params=%s 得到 %d 行，%v", params, len(rows), err)
		}
	}
}
