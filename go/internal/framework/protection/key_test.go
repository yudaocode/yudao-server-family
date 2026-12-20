package protection

import (
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
)

type stringerArg struct{ id int }

func (s stringerArg) String() string { return "S#" + string(rune('0'+s.id)) }

type reqVO struct {
	Mobile string
	Scene  *int
	Tags   []string
	hidden string
}

func TestJoinArgsMatchesJavaToString(t *testing.T) {
	scene := 21
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	cases := []struct {
		args []any
		want string
	}{
		{nil, ""},
		{[]any{}, ""},
		// null 为空串；gin 上下文、请求与 Servlet 对象一样排除
		{[]any{nil, 1, c, c.Request, "x"}, ",1,,,x"},
		{[]any{true, int64(-3), 1.5, []int{1, 2}}, "true,-3,1.5,[1, 2]"},
		{[]any{map[string]int{"b": 2, "a": 1}}, "{a=1, b=2}"},
		{[]any{stringerArg{id: 7}}, "S#7"},
		{[]any{(*reqVO)(nil)}, ""},
		{[]any{&reqVO{Mobile: "138", Scene: &scene, Tags: nil, hidden: "h"}}, "reqVO{Mobile=138, Scene=21, Tags=null}"},
	}
	for _, tc := range cases {
		if got := JoinArgs(tc.args); got != tc.want {
			t.Errorf("JoinArgs(%v) = %q, want %q", tc.args, got, tc.want)
		}
	}
}

func TestKeyParts(t *testing.T) {
	var empty KeyContext
	if empty.UserPart() != "nullnull" || empty.ClientIPPart() != "null" {
		t.Fatalf("未登录、没有请求应拼 null: %q %q", empty.UserPart(), empty.ClientIPPart())
	}
	id, userType, ip := int64(1), 2, "10.0.0.1"
	full := KeyContext{LoginUserID: &id, LoginUserType: &userType, ClientIP: &ip}
	if full.UserPart() != "12" || full.ClientIPPart() != ip {
		t.Fatalf("UserPart/ClientIPPart: %q %q", full.UserPart(), full.ClientIPPart())
	}
	// Hutool SecureUtil.md5 为小写十六进制
	if MD5("abc") != "900150983cd24fb0d6963f7d28e17f72" {
		t.Fatal(MD5("abc"))
	}
}

func TestFromGinWithoutLogin(t *testing.T) {
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest("POST", "/x", nil)
	c.Request.Header.Set("X-Forwarded-For", "10.1.2.3, 10.0.0.1")
	key := FromGin(c, "m", 1)
	if key.LoginUserID != nil || key.ClientIPPart() != "10.1.2.3" || key.Method != "m" || len(key.Args) != 1 {
		t.Fatalf("%+v", key)
	}
	if FromGin(nil, "m").ClientIP != nil {
		t.Fatal("没有请求时 IP 应为 nil")
	}
}
