package user

import (
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
)

func ptr[T any](value T) *T { return &value }

func TestImportViolationsFollowDeclarationOrder(t *testing.T) {
	req := &UserSaveReqVO{Username: ptr("a!"), Email: ptr("bad"), Mobile: ptr("123"), Password: ptr("123456")}
	want := "username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, email: 邮箱格式不正确, mobile: 手机号格式不正确"
	if got := web.Violations(req); got != want {
		t.Fatalf("Violations = %q, want %q", got, want)
	}
}

func TestImportViolationsListEveryRule(t *testing.T) {
	req := &UserSaveReqVO{Username: ptr(" "), Password: ptr("123")}
	want := "username: 用户账号不能为空, username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, password: 密码长度为 4-16 位"
	if got := web.Violations(req); got != want {
		t.Fatalf("Violations = %q, want %q", got, want)
	}
	// null 只触发 @NotBlank，@Pattern、@Length 对 null 通过
	if got := web.Violations(&UserSaveReqVO{Password: ptr("123456")}); got != "username: 用户账号不能为空" {
		t.Fatalf("Violations(null username) = %q", got)
	}
	if got := web.Violations(&UserSaveReqVO{Username: ptr("yunai"), Nickname: ptr("芋道"), Password: ptr("123456")}); got != "" {
		t.Fatalf("Violations(valid) = %q", got)
	}
}

func TestFailureMapKeepsFirstPosition(t *testing.T) {
	var resp UserImportRespVO
	resp.CreateUsernames, resp.UpdateUsernames = []string{}, []string{}
	resp.FailureUsernames.put("a", "1")
	resp.FailureUsernames.put("b<", "2")
	resp.FailureUsernames.put("a", "3")
	resp.FailureUsernames.putIf("c", "")
	data, err := web.Marshal(resp) // 响应按 Jackson 不转义 HTML 字符
	if err != nil {
		t.Fatal(err)
	}
	data = []byte(strings.TrimSuffix(string(data), "\n"))
	want := `{"createUsernames":[],"updateUsernames":[],"failureUsernames":{"a":"3","b<":"2"}}`
	if string(data) != want {
		t.Fatalf("json = %s, want %s", data, want)
	}
	empty, _ := json.Marshal(FailureMap{})
	if string(empty) != "{}" {
		t.Fatalf("empty = %s", empty)
	}
}

// 缺少 file 文件部件时，先于权限判定按系统异常返回（Java 实跑：output/opus56-go/java-import）。
func TestImportWithoutFile(t *testing.T) {
	part := func(disposition string) string {
		return "--b\r\nContent-Disposition: form-data; " + disposition + "\r\n\r\nx\r\n--b--\r\n"
	}
	for name, request := range map[string][2]string{
		"只有文本部件":       {"multipart/form-data; boundary=b", part(`name="other"`)},
		"file 没有文件名":   {"multipart/form-data; boundary=b", part(`name="file"`)},
		"文件部件叫别的名字":    {"multipart/form-data; boundary=b", part(`name="files"; filename="a.xlsx"`)},
		"不是 multipart": {"application/json", "{}"},
	} {
		recorder := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(recorder)
		c.Request = httptest.NewRequest("POST", "/admin-api/system/user/import", strings.NewReader(request[1]))
		c.Request.Header.Set("Content-Type", request[0])
		(&Handler{}).importExcel(c)
		var body struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
		}
		if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil || recorder.Code != 200 || body.Code != 500 || body.Msg != "系统异常" {
			t.Errorf("%s：HTTP %d %s，应为系统异常", name, recorder.Code, recorder.Body)
		}
	}
}

// updateSupport 有文件部件时报类型错误，不看同名文本；缺少 file 文件部件仍先按系统异常。期望值是固定 Java 9be291b8 的实跑返回。
func TestImportUpdateSupportFile(t *testing.T) {
	part := func(disposition string) string {
		return "--b\r\nContent-Disposition: form-data; " + disposition + "\r\n\r\ntrue\r\n"
	}
	const (
		partType = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"
		prefix   = "请求参数类型错误:Method parameter 'updateSupport': Failed to convert value of type '"
		one      = prefix + partType + "' to required type 'java.lang.Boolean'; Cannot convert value of type '" + partType + "' to required type 'java.lang.Boolean' for property 'updateSupport': PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '" + partType + "'"
		two      = prefix + "java.util.ArrayList' to required type 'java.lang.Boolean'; Failed to convert from type [java.util.ArrayList<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]"
	)
	file, support, text := part(`name="file"; filename="a.xlsx"`), part(`name="updateSupport"; filename=""`), part(`name="updateSupport"`)
	for _, c := range []struct {
		name, query, body string
		code              int
		msg               string
	}{
		{"文件", "", support + file, 400, one},
		{"有文本也有文件", "", text + support + file, 400, one},
		{"查询串与文件", "?updateSupport=1", support + file, 400, one},
		{"两个文件", "", support + support + file, 400, two},
		{"没有 file", "", support, 500, "系统异常"},
	} {
		recorder := httptest.NewRecorder()
		ctx, _ := gin.CreateTestContext(recorder)
		ctx.Request = httptest.NewRequest("POST", "/admin-api/system/user/import"+c.query, strings.NewReader(c.body+"--b--\r\n"))
		ctx.Request.Header.Set("Content-Type", "multipart/form-data; boundary=b")
		(&Handler{}).importExcel(ctx)
		var body struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
		}
		if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil || body.Code != c.code || body.Msg != c.msg {
			t.Errorf("%s：HTTP %d %s", c.name, recorder.Code, recorder.Body)
		}
	}
}

func TestHutoolBlank(t *testing.T) {
	for text, want := range map[string]bool{"": true, " \t": true, "\u3000": true, "\ufeff\u3164": true, " a ": false} {
		if got := hutoolBlank(text); got != want {
			t.Fatalf("hutoolBlank(%q) = %v", text, got)
		}
	}
}
