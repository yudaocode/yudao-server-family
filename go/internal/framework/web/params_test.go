package web

import (
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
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

	// 缺参报错；单个空串是空集合；`,`、空白、多个值里的空串仍是 null 成员
	lists := []struct {
		query        string
		values, null int
		empty        bool
	}{
		{"ids=", 0, -1, true},
		{"ids=,", 0, 0, false},
		{"ids=+", 0, 0, false},
		{"ids=&ids=1", 1, 0, false},
		{"ids=1&ids=", 1, 1, false},
	}
	for _, item := range lists {
		query, _ := url.ParseQuery(item.query)
		ids, err := Params{query: query}.RequiredLongList("ids")
		if err != nil || len(ids.Values) != item.values || ids.NullAt != item.null || ids.Empty() != item.empty {
			t.Errorf("%s: %+v %v", item.query, ids, err)
		}
	}
	if _, err := (Params{query: url.Values{}}).RequiredLongList("ids"); err == nil {
		t.Error("缺少 ids 应报错")
	}

	// List<String>：单个值拆分并 trim 各段（Spring 6.2.19 StringToCollectionConverter 源码），多个值原样
	stringLists := []struct {
		query string
		want  []string
	}{
		{"t=", []string{}},
		{"t=+a+,,b", []string{"a", "", "b"}},
		{"t=%C2%A0a", []string{"\u00a0a"}},
		{"t=+a&t=b,c", []string{" a", "b,c"}},
	}
	for _, item := range stringLists {
		query, _ := url.ParseQuery(item.query)
		got, err := Params{query: query}.RequiredStringList("t")
		if err != nil || got == nil || fmt.Sprintf("%q", got) != fmt.Sprintf("%q", item.want) {
			t.Errorf("%s: %q %v", item.query, got, err)
		}
	}
	if _, err := (Params{query: url.Values{}}).RequiredStringList("t"); err == nil {
		t.Error("缺少 t 应报错")
	}
}

// TestURLEncodedMaxPostSize 表单体按 Tomcat Connector 默认 maxPostSize 2 MiB：声明长度超限不读，分块读到超限放弃，
// 查询串照常；JSON 体不受这个上限影响。
func TestURLEncodedMaxPostSize(t *testing.T) {
	form := func(size int) string {
		prefix := "token=abc&pad="
		return prefix + strings.Repeat("x", size-len(prefix))
	}
	call := func(method, contentType, body string, chunked bool) (*gin.Context, Params) {
		c, _ := gin.CreateTestContext(httptest.NewRecorder())
		c.Request = httptest.NewRequest(method, "/x?q=1", strings.NewReader(body))
		c.Request.Header.Set("Content-Type", contentType)
		if chunked {
			c.Request.ContentLength = -1
		}
		return c, ParamsOf(c)
	}
	const urlencoded = "application/x-www-form-urlencoded; charset=UTF-8"
	cases := []struct {
		name      string
		method    string
		size      int
		chunked   bool
		wantToken bool
	}{
		{"刚好 2 MiB", http.MethodPost, formMaxPostSize, false, true},
		{"声明长度超限", http.MethodPost, formMaxPostSize + 1, false, false},
		{"分块刚好 2 MiB", http.MethodPost, formMaxPostSize, true, true},
		{"分块超限", http.MethodPost, formMaxPostSize + 1, true, false},
		// FormContentFilter：PUT、PATCH、DELETE 的表单体也是参数（不受 maxPostSize 限制）；GET 不读
		{"PUT 读表单体", http.MethodPut, 64, false, true},
		{"PUT 不按 2 MiB 截止", http.MethodPut, formMaxPostSize + 1, false, true},
		{"DELETE 读表单体", http.MethodDelete, 64, false, true},
		{"GET 不读表单体", http.MethodGet, 64, false, false},
	}
	for _, item := range cases {
		_, params := call(item.method, urlencoded, form(item.size), item.chunked)
		_, hasToken := params.String("token")
		if q, _ := params.String("q"); hasToken != item.wantToken || q != "1" {
			t.Errorf("%s: token %v，q %q", item.name, hasToken, q)
		}
	}

	// JSON 体：取参数不读正文，之后照常读完整个正文
	body := `{"a":"` + strings.Repeat("x", 3<<20) + `"}`
	c, params := call(http.MethodPost, "application/json", body, false)
	if _, ok := params.String("a"); ok {
		t.Error("JSON 体不是参数")
	}
	if read, err := io.ReadAll(c.Request.Body); err != nil || len(read) != len(body) {
		t.Errorf("JSON 体读到 %d 字节：%v", len(read), err)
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

// Spring 6.2.19 ServletServerHttpRequest#getBodyFromServletRequestParameters：查询串在前、表单体在后，同名的值连在一起，
// 按 URLEncoder 重新编码（`*` 不编码、`~` 编码、空格为 `+`）。
func TestFormPostBody(t *testing.T) {
	call := func(method, target, contentType, body string) (string, bool) {
		c, _ := gin.CreateTestContext(httptest.NewRecorder())
		c.Request = httptest.NewRequest(method, target, strings.NewReader(body))
		c.Request.Header.Set("Content-Type", contentType)
		return FormPostBody(c)
	}
	const form = "application/x-www-form-urlencoded;charset=UTF-8"
	got, ok := call(http.MethodPost, "/x?b=1&a=%7E", form, "a=2&c=%E6%88%90+%2A&d&b=3")
	if want := "b=1&b=3&a=%7E&a=2&c=%E6%88%90+*&d="; !ok || got != want {
		t.Fatalf("%v %q，期望 %q", ok, got, want)
	}
	if got, ok = call(http.MethodPost, "/x", form, ""); !ok || got != "" {
		t.Fatalf("空表单：%v %q", ok, got)
	}
	for _, item := range [][2]string{{http.MethodPost, "application/json"}, {http.MethodPost, "Application/X-WWW-Form-Urlencoded"},
		{http.MethodPut, form}} {
		if _, ok = call(item[0], "/x", item[1], "a=1"); ok {
			t.Fatalf("%v 不是表单 POST", item)
		}
	}
}
