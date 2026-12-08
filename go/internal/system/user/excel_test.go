package user

import (
	"encoding/json"
	"strings"
	"testing"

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

func TestHutoolBlank(t *testing.T) {
	for text, want := range map[string]bool{"": true, " \t": true, "\u3000": true, "\ufeff\u3164": true, " a ": false} {
		if got := hutoolBlank(text); got != want {
			t.Fatalf("hutoolBlank(%q) = %v", text, got)
		}
	}
}
