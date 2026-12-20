package web

import (
	"context"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/security"
)

func init() {
	gin.SetMode(gin.TestMode)
}

func TestLongAndTimeJSON(t *testing.T) {
	type payload struct {
		Small  Long  `json:"small"`
		Edge   Long  `json:"edge"`
		Negate Long  `json:"negate"`
		Inside Long  `json:"inside"`
		Null   *Long `json:"null"`
		At     Time  `json:"at"`
		HTML   string
	}
	body, err := Marshal(payload{
		Small: 1, Edge: 9007199254740991, Negate: -9007199254740991, Inside: 9007199254740990,
		At: Time(time.Date(2026, 1, 2, 3, 4, 5, 6_000_000, time.UTC)), HTML: "<a&b>",
	})
	want := `{"small":1,"edge":"9007199254740991","negate":"-9007199254740991","inside":9007199254740990,` +
		`"null":null,"at":1767323045006,"HTML":"<a&b>"}`
	if err != nil || string(body) != want {
		t.Fatalf("Marshal = %s, %v", body, err)
	}
}

func TestExceptionFormat(t *testing.T) {
	code := exception.ErrorCode{Code: 1002000004, Msg: "验证码不正确，原因：{}"}
	if got := exception.New(code, "验证失败").Msg; got != "验证码不正确，原因：验证失败" {
		t.Fatalf("New = %s", got)
	}
	if got := exception.New(code).Msg; got != "验证码不正确，原因：{}" {
		t.Fatalf("无参数时原样保留: %s", got)
	}
}

type bindTarget struct {
	Name    string `json:"name" validate:"required,max=4" msg:"required=名字不能为空;max=名字过长"`
	Age     *int32 `json:"age" validate:"required" msg:"required=年龄不能为空"`
	Enabled *bool  `json:"enabled"`
	ID      *int64 `json:"id"`
}

func bind(t *testing.T, contentType, body string) (*bindTarget, error) {
	t.Helper()
	recorder := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(recorder)
	c.Request = httptest.NewRequest(http.MethodPost, "/x", strings.NewReader(body))
	if contentType != "" {
		c.Request.Header.Set("Content-Type", contentType)
	}
	var target bindTarget
	err := BindJSON(c, &target)
	return &target, err
}

func serviceMessage(err error) string {
	var service *exception.ServiceError
	if errors.As(err, &service) {
		return service.Msg
	}
	return ""
}

func TestBindJSONCoercionAndMessages(t *testing.T) {
	target, err := bind(t, "application/json;charset=UTF-8", `{"name":12,"age":"30","enabled":"true","id":1.9,"unknown":[1]}`)
	if err != nil || target.Name != "12" || *target.Age != 30 || !*target.Enabled || *target.ID != 1 {
		t.Fatalf("宽松转换失败: %+v %v", target, err)
	}
	target, err = bind(t, "application/json", `{"name":"a","age":"","enabled":""}`)
	if serviceMessage(err) != "请求参数不正确:年龄不能为空" || target.Enabled != nil {
		t.Fatalf("空串应转 null: %v", err)
	}
	cases := []struct {
		contentType, body, message string
	}{
		{"text/plain", `{}`, "请求类型不正确:Content-Type 'text/plain' is not supported"},
		{"", `{}`, "请求类型不正确:Content-Type 'application/octet-stream' is not supported"},
		{"application/json", ``, "请求参数类型错误: request body 缺失"},
		{"application/json", `null`, "请求参数类型错误: request body 缺失"},
		{"application/json", `[]`, "请求参数类型错误"},
		{"application/json", `{"name":{}}`, "请求参数类型错误:name"},
		{"application/json", `{"age":"abc"}`, "请求参数类型错误:abc"},
		{"application/json", `{"age":true}`, "请求参数类型错误:age"},
		{"application/json", `{"enabled":"yes"}`, "请求参数类型错误:yes"},
		{"application/json", `{"age":1}`, "请求参数不正确:名字不能为空"},
		{"application/json", `{"name":"abcde"}`, "请求参数不正确:名字过长"},
		{"application/vnd.api+json", `{"name":"a"}`, "请求参数不正确:年龄不能为空"},
	}
	for _, c := range cases {
		if _, err := bind(t, c.contentType, c.body); serviceMessage(err) != c.message {
			t.Errorf("%s %s: 得到 %v，期望 %s", c.contentType, c.body, err, c.message)
		}
	}
	if _, err := bind(t, "application/json", `{"name":`); err == nil || serviceMessage(err) != "" {
		t.Fatalf("JSON 语法错误应按系统异常: %v", err)
	}
}

type scalarTarget struct {
	Integer *int32  `json:"integer"`
	Long    *int64  `json:"long"`
	Flag    *bool   `json:"flag"`
	Name    *string `json:"name"`
}

// TestDecodeJSONMatchesJackson 期望值来自 Jackson 2.21.4 实跑（Spring 默认配置），见 go/AGENTS.md「JSON 标量」。
func TestDecodeJSONMatchesJackson(t *testing.T) {
	const systemError = "<系统异常>"
	decode := func(body string) (*scalarTarget, string) {
		var target scalarTarget
		err := DecodeJSON([]byte(body), &target)
		switch {
		case err == nil:
			return &target, ""
		case serviceMessage(err) == "":
			return &target, systemError
		default:
			return &target, serviceMessage(err)
		}
	}
	show := func(target *scalarTarget) string {
		parts := []string{}
		if target.Integer != nil {
			parts = append(parts, "integer="+strconv.FormatInt(int64(*target.Integer), 10))
		}
		if target.Long != nil {
			parts = append(parts, "long="+strconv.FormatInt(*target.Long, 10))
		}
		if target.Flag != nil {
			parts = append(parts, "flag="+strconv.FormatBool(*target.Flag))
		}
		if target.Name != nil {
			parts = append(parts, "name="+*target.Name)
		}
		return strings.Join(parts, ",")
	}
	cases := []struct{ body, want, message string }{
		// Integer：字符串按 Java trim 后 parseInt，空串与 "null" 为 null
		{`{"integer":" 12 "}`, "integer=12", ""},
		{`{"integer":"\t+5\n"}`, "integer=5", ""},
		{`{"integer":"-0"}`, "integer=0", ""},
		{`{"integer":"0012"}`, "integer=12", ""},
		{`{"integer":"12\u0000"}`, "integer=12", ""},
		{`{"integer":"١٢"}`, "integer=12", ""},
		{`{"integer":"１２"}`, "integer=12", ""},
		{`{"integer":"𝟏𝟐"}`, "", "请求参数类型错误:𝟏𝟐"},
		{"{\"integer\":\"\u00a012\"}", "", "请求参数类型错误:\u00a012"},
		{"{\"integer\":\"\u300012\"}", "", "请求参数类型错误:\u300012"},
		{`{"integer":"-١٢"}`, "integer=-12", ""},
		{`{"integer":"๑๒"}`, "integer=12", ""},
		{`{"integer":"١٢٣٤٥٦٧٨٩٠١"}`, "", "请求参数类型错误:١٢٣٤٥٦٧٨٩٠١"},
		{`{"integer":""}`, "", ""},
		{`{"integer":"   "}`, "", ""},
		{`{"integer":"null"}`, "", ""},
		{`{"integer":"NULL"}`, "", "请求参数类型错误:NULL"},
		{`{"integer":" 12.3 "}`, "", "请求参数类型错误:12.3"},
		{`{"integer":"1e2"}`, "", "请求参数类型错误:1e2"},
		{`{"integer":"0x10"}`, "", "请求参数类型错误:0x10"},
		{`{"integer":"1_000"}`, "", "请求参数类型错误:1_000"},
		{`{"integer":"+"}`, "", "请求参数类型错误:+"},
		{`{"integer":"-"}`, "", "请求参数类型错误:-"},
		{`{"integer":"2147483647"}`, "integer=2147483647", ""},
		{`{"integer":"-2147483648"}`, "integer=-2147483648", ""},
		{`{"integer":"2147483648"}`, "", "请求参数类型错误:2147483648"},
		{`{"integer":"99999999999"}`, "", "请求参数类型错误:99999999999"},
		// Integer：JSON 浮点先按未截断的值判断范围，再向零截断
		{`{"integer":2.9}`, "integer=2", ""},
		{`{"integer":-0.5}`, "integer=0", ""},
		{`{"integer":1e2}`, "integer=100", ""},
		{`{"integer":2147483647.0}`, "integer=2147483647", ""},
		{`{"integer":-2147483648.0}`, "integer=-2147483648", ""},
		{`{"integer":2147483647.5}`, "", systemError},
		{`{"integer":-2147483648.5}`, "", systemError},
		{`{"integer":2147483648.0}`, "", systemError},
		{`{"integer":1e20}`, "", systemError},
		{`{"integer":3000000000}`, "", systemError},
		{`{"integer":true}`, "", "请求参数类型错误:integer"},
		{`{"integer":{}}`, "", "请求参数类型错误:integer"},
		{`{"integer":[1]}`, "", "请求参数类型错误:integer"},
		// Long
		{`{"long":"9223372036854775807"}`, "long=9223372036854775807", ""},
		{`{"long":"-9223372036854775808"}`, "long=-9223372036854775808", ""},
		{`{"long":"9223372036854775808"}`, "", "请求参数类型错误:9223372036854775808"},
		{`{"long":" 12 "}`, "long=12", ""},
		{`{"long":"١٢"}`, "long=12", ""},
		{`{"long":"𝟏𝟐"}`, "", "请求参数类型错误:𝟏𝟐"},
		{`{"long":9223372036854775808}`, "", systemError},
		{`{"long":1e19}`, "", systemError},
		{`{"long":9.3e18}`, "", systemError},
		{`{"long":-9.3e18}`, "", systemError},
		{`{"long":9223372036854775807.0}`, "long=9223372036854775807", ""},
		{`{"long":-9223372036854775808.0}`, "long=-9223372036854775808", ""},
		{`{"long":9.5}`, "long=9", ""},
		// Boolean
		{`{"flag":1}`, "flag=true", ""},
		{`{"flag":-1}`, "flag=true", ""},
		{`{"flag":123456789012345678901234567890}`, "flag=true", ""},
		{`{"flag":0}`, "flag=false", ""},
		{`{"flag":-0}`, "flag=false", ""},
		{`{"flag":1.0}`, "", "请求参数类型错误:flag"},
		{`{"flag":" TRUE "}`, "flag=true", ""},
		{`{"flag":"False"}`, "flag=false", ""},
		{`{"flag":"tRue"}`, "", "请求参数类型错误:tRue"},
		{`{"flag":"1"}`, "", "请求参数类型错误:1"},
		{`{"flag":"null"}`, "", ""},
		{`{"flag":[]}`, "", "请求参数类型错误:flag"},
		// String
		{`{"name":"null"}`, "name=null", ""},
		{`{"name":1.50}`, "name=1.50", ""},
		{`{"name":1e2}`, "name=1e2", ""},
		{`{"name":-0}`, "name=-0", ""},
		{`{"name":true}`, "name=true", ""},
		{`{"name":["a"]}`, "", "请求参数类型错误:name"},
		// 根值、尾随输入、重复字段
		{`[]`, "", "请求参数类型错误"},
		{`"x"`, "", "请求参数类型错误"},
		{`1`, "", "请求参数类型错误"},
		{`true`, "", "请求参数类型错误"},
		{`null`, "", "请求参数类型错误: request body 缺失"},
		{`{"integer":1}}`, "integer=1", ""},
		{`{"integer":1} garbage`, "integer=1", ""},
		{`{"integer":1}{`, "integer=1", ""},
		{`{"integer":1,"integer":2}`, "integer=2", ""},
		{`{"integer":null,"integer":"7"}`, "integer=7", ""},
		// 成员按文档顺序处理，遇到第一个错误即停，之后的输入（包括语法错误）不再读
		{`{"integer":"abc","integer":1}`, "", "请求参数类型错误:abc"},
		{`{"integer":1,"integer":"abc"}`, "", "请求参数类型错误:abc"},
		{`{"integer":"abc",`, "", "请求参数类型错误:abc"},
		{`{"flag":{},"integer":"abc"}`, "", "请求参数类型错误:flag"},
		{`{"integer":"abc","flag":{}}`, "", "请求参数类型错误:abc"},
		{`{"name":"a","name":["b"]}`, "", "请求参数类型错误:name"},
		{`{"unknown":[1,2,{"a":}],"integer":1}`, "", systemError},
		{`{"integer":1,"unknown":[1,`, "", systemError},
		{`"x`, "", systemError},
		{`[1,`, "", "请求参数类型错误"},
		{"\xEF\xBB\xBF{\"integer\":5}", "integer=5", ""},
		{"\xEF\xBB\xBF {\"integer\":5}", "integer=5", ""},
		{" \t\n", "", "请求参数类型错误"},
		{`{"integer":2,}`, "", systemError},
		{`{'integer':2}`, "", systemError},
		{"{\"name\":\"a\u0001b\"}", "", systemError},
		// 根值：Jackson 实跑（e2e test_json_root.py 的 root_probe.tsv 与 MockMvc 结果）
		{`""`, "", "请求参数类型错误:"},
		{`" " {}`, "", "请求参数类型错误:"},
		{`"sample" {}`, "", "请求参数类型错误"},
		{`false]`, "", "请求参数类型错误"},
		{`null{}`, "", "请求参数类型错误: request body 缺失"},
		{"-1.5e3\t{}", "", "请求参数类型错误"},
		{`7{}`, "", systemError},
		{`01 {}`, "", systemError},
		{`truex`, "", systemError},
		{`true中`, "", systemError},
		// 值以容器开始而字段不收：在起始记号上报类型错误，之后的语法错误读不到
		{`{"name":[1,`, "", "请求参数类型错误:name"},
		{`{"name":"a","integer":{`, "", "请求参数类型错误:integer"},
		{`{"name":"a"`, "", systemError},
		// 数字长度上限 1000（未知字段同样）；先出现的绑定错误优先
		{`{"unknown":` + strings.Repeat("1", 1001) + `}`, "", systemError},
		{`{"integer":"x","unknown":` + strings.Repeat("1", 1001) + `}`, "", "请求参数类型错误:x"},
		{`{"unknown":` + strings.Repeat("1", 1000) + `,"integer":1}`, "integer=1", ""},
	}
	for _, c := range cases {
		target, message := decode(c.body)
		got := ""
		if message == "" {
			got = show(target)
		}
		if got != c.want || message != c.message {
			t.Errorf("%s: 得到 %q / %q，期望 %q / %q", c.body, got, message, c.want, c.message)
		}
	}
}

type lengthTarget struct {
	Password string `json:"password" validate:"required,length=4-16" msg:"required=密码不能为空;length=密码长度为 4-16 位"`
}

func TestLengthCountsUTF16(t *testing.T) {
	cases := []struct {
		password string
		ok       bool
	}{
		{"abcd", true}, {"abc", false}, {"芋道源码", true}, {"😀😀", true}, {"😀a", false},
		{strings.Repeat("😀", 8), true}, {strings.Repeat("😀", 8) + "a", false}, {strings.Repeat("a", 16), true},
	}
	for _, c := range cases {
		err := Validate(&lengthTarget{Password: c.password})
		if (err == nil) != c.ok || (!c.ok && serviceMessage(err) != "请求参数不正确:密码长度为 4-16 位") {
			t.Errorf("%q: %v", c.password, err)
		}
	}
}

// slowBody 每次读取前等待 pause，按 chunk 返回数据。
type slowBody struct {
	data  []byte
	chunk int
	pause time.Duration
}

func (b *slowBody) Read(p []byte) (int, error) {
	if len(b.data) == 0 {
		return 0, io.EOF
	}
	time.Sleep(b.pause)
	n := copy(p[:min(len(p), b.chunk)], b.data)
	b.data = b.data[n:]
	return n, nil
}

func TestBodyReadTimeout(t *testing.T) {
	const timeout = 300 * time.Millisecond
	type result struct {
		size int
		err  error
		done bool
	}
	results := make(chan result, 1)
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if r.URL.Path == "/long" {
			// 请求体读完后处理器继续执行较久，不受读取超时影响
			select {
			case <-time.After(2 * timeout):
			case <-r.Context().Done():
			}
		}
		results <- result{size: len(body), err: err, done: r.Context().Err() == nil}
		_, _ = w.Write([]byte("ok"))
	})
	server := httptest.NewServer(WithBodyReadTimeout(handler, timeout))
	defer server.Close()

	// 总时长超过 timeout、每次停顿都不超过：正常读完
	steady := &slowBody{data: []byte(strings.Repeat("x", 8)), chunk: 1, pause: timeout / 4}
	response, err := http.Post(server.URL+"/steady", "application/octet-stream", steady)
	if err != nil {
		t.Fatalf("持续发送的请求失败: %v", err)
	}
	_ = response.Body.Close()
	if got := <-results; got.err != nil || got.size != 8 {
		t.Fatalf("持续发送: %+v", got)
	}

	// 处理器执行超过 timeout：上下文不被取消
	response, err = http.Post(server.URL+"/long", "application/json", strings.NewReader("{}"))
	if err != nil {
		t.Fatalf("长处理请求失败: %v", err)
	}
	_ = response.Body.Close()
	if got := <-results; got.err != nil || !got.done {
		t.Fatalf("长处理: %+v", got)
	}

	// 发送一部分后停顿超过 timeout：本次读取失败
	connection, err := net.Dial("tcp", server.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer connection.Close()
	_, _ = io.WriteString(connection, "POST /stall HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\nabc")
	select {
	case got := <-results:
		if got.err == nil {
			t.Fatalf("停顿的请求体应读取失败: %+v", got)
		}
	case <-time.After(10 * timeout):
		t.Fatal("停顿的请求体没有超时")
	}
}

type fakeBackend struct {
	tokens      map[string]*security.LoginUser
	permissions map[int64][]string
	invalid     map[int64]error
	failToken   bool
}

func (b *fakeBackend) CheckAccessToken(_ context.Context, token string) (*security.LoginUser, error) {
	if b.failToken {
		return nil, errors.New("数据库不可用")
	}
	if user, ok := b.tokens[token]; ok {
		copied := *user
		return &copied, nil
	}
	return nil, exception.Of(401, "访问令牌不存在")
}

func (b *fakeBackend) HasAnyPermissions(_ context.Context, user *security.LoginUser, tenantID int64, permissions ...string) (bool, error) {
	if tenantID != user.TenantID {
		return false, nil
	}
	for _, owned := range b.permissions[user.ID] {
		for _, permission := range permissions {
			if owned == permission {
				return true, nil
			}
		}
	}
	return false, nil
}

func (b *fakeBackend) ValidTenant(_ context.Context, tenantID int64) error {
	return b.invalid[tenantID]
}

func (b *fakeBackend) GetDeptDataPermission(_ context.Context, _, _ int64) (datapermission.DeptDataPermission, error) {
	return datapermission.DeptDataPermission{All: true}, nil
}

func newTestRouter(backend *fakeBackend) *gin.Engine {
	router := gin.New()
	// 与 app.newRouter 一致
	router.HandleMethodNotAllowed = true
	router.RedirectTrailingSlash = false
	router.RedirectFixedPath = false
	router.Use(Recovery(), CORS(), Authenticate(backend))
	routes := NewRouteGroup(router.Group("/admin-api"))
	router.NoRoute(routes.NoRoute)
	router.NoMethod(routes.NoMethod)
	echo := func(c *gin.Context) {
		scope, err := TenantScope(c)
		if err != nil {
			Fail(c, err)
			return
		}
		visiting := false
		if user := LoginUser(c); user != nil {
			visiting = user.IsVisiting()
		}
		Success(c, map[string]any{"scope": scope.String(), "visiting": visiting})
	}
	routes.Handle(http.MethodGet, "/system/open", PermitAll, echo)
	routes.Handle(http.MethodGet, "/system/ignore", PermitAllTenantIgnore, echo)
	routes.Handle(http.MethodGet, "/system/public/*path", Access{PermitAll: true, PathPermitAll: true, TenantIgnore: true}, echo)
	routes.Handle(http.MethodGet, "/system/public-tenant", Access{PermitAll: true, PathPermitAll: true}, echo)
	routes.Handle(http.MethodGet, "/system/mine", Authenticated, echo)
	routes.Handle(http.MethodGet, "/system/auth/mine", Authenticated, echo)
	routes.Handle(http.MethodPost, "/system/form", Authenticated, echo)
	routes.Handle(http.MethodPut, "/system/form", Authenticated, echo)
	routes.Handle(http.MethodGet, "/system/guarded", RequirePermission("system:user:query"), echo)
	routes.Handle(http.MethodGet, "/system/panic", PermitAllTenantIgnore, func(*gin.Context) { panic("boom") })
	return router
}

func serve(router *gin.Engine, method, path string, headers map[string]string) *httptest.ResponseRecorder {
	return serveBody(router, method, path, headers, "")
}

func serveBody(router *gin.Engine, method, path string, headers map[string]string, body string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, path, strings.NewReader(body))
	for name, value := range headers {
		request.Header.Set(name, value)
	}
	recorder := httptest.NewRecorder()
	router.ServeHTTP(recorder, request)
	return recorder
}

func TestGuardOrder(t *testing.T) {
	backend := &fakeBackend{
		tokens: map[string]*security.LoginUser{
			"admin":  {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
			"tenant": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 2},
			"member": {ID: 3, UserType: enums.UserTypeMember, TenantID: 1},
			"stale":  {ID: 4, UserType: enums.UserTypeAdmin, TenantID: 9},
		},
		permissions: map[int64][]string{1: {"system:user:query", security.VisitTenantPermission}},
		invalid:     map[int64]error{9: exception.Of(1002015002, "名字为【过期】的租户已过期")},
	}
	router := newTestRouter(backend)
	cases := []struct {
		name, method, path string
		headers            map[string]string
		body               string
	}{
		{"匿名访问受保护接口", "GET", "/admin-api/system/mine", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"无效令牌按匿名", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer bad", "tenant-id": "1"}, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"免登录缺租户", "GET", "/admin-api/system/open", nil, `{"code":400,"data":null,"msg":"请求的租户标识未传递，请进行排查"}`},
		{"免登录租户无效", "GET", "/admin-api/system/open", map[string]string{"tenant-id": "9"}, `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`},
		{"非数字租户头按未传", "GET", "/admin-api/system/open", map[string]string{"tenant-id": "x"}, `{"code":400,"data":null,"msg":"请求的租户标识未传递，请进行排查"}`},
		{"忽略租户", "GET", "/admin-api/system/ignore", nil, `{"code":0,"data":{"scope":"ignore(@TenantIgnore 接口)","visiting":false},"msg":""}`},
		{"登录后默认用户租户", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"令牌查询参数", "GET", "/admin-api/system/mine?token=admin", nil, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"跨租户", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin", "tenant-id": "2"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"跨租户先于租户校验", "GET", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer admin", "tenant-id": "9"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"会员令牌", "GET", "/admin-api/system/open", map[string]string{"Authorization": "Bearer member", "tenant-id": "1"}, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"缺权限", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer tenant"}, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"有权限", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"切换租户无权限", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":403,"data":null,"msg":"您无权切换租户"}`},
		{"切换租户跳过权限码", "GET", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer admin", "visit-tenant-id": "2"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":true},"msg":""}`},
		{"切换与当前相同", "GET", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "2"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":false},"msg":""}`},
		{"认证路径不切换", "GET", "/admin-api/system/auth/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":0,"data":{"scope":"tenant(2)","visiting":false},"msg":""}`},
		{"未匹配匿名", "GET", "/admin-api/none", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"未匹配已登录", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer admin"}, `{"code":404,"data":null,"msg":"请求地址不存在:admin-api/none"}`},
		{"方法不匹配", "POST", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin"}, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'POST' is not supported"}`},
		{"未匹配先过跨租户", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer admin", "tenant-id": "2"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"未匹配先校验租户", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer stale"}, `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`},
		{"方法不匹配先过跨租户", "POST", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer admin", "tenant-id": "2"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"方法不匹配先校验租户", "POST", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer stale"}, `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`},
		{"忽略租户路径的方法不匹配", "POST", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer stale"}, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'POST' is not supported"}`},
		{"忽略租户路径仍查跨租户", "POST", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer stale", "tenant-id": "1"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"非 API 前缀不过租户", "GET", "/other", map[string]string{"Authorization": "Bearer stale", "tenant-id": "1"}, `{"code":404,"data":null,"msg":"请求地址不存在:other"}`},
		{"未匹配先校验切换租户", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":403,"data":null,"msg":"您无权切换租户"}`},
		{"未匹配有切换权限", "GET", "/admin-api/none", map[string]string{"Authorization": "Bearer admin", "visit-tenant-id": "2"}, `{"code":404,"data":null,"msg":"请求地址不存在:admin-api/none"}`},
		{"方法不匹配不校验切换租户", "POST", "/admin-api/system/mine", map[string]string{"Authorization": "Bearer tenant", "visit-tenant-id": "1"}, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'POST' is not supported"}`},
		{"panic", "GET", "/admin-api/system/panic", nil, `{"code":500,"data":null,"msg":"系统异常"}`},
		{"HEAD 免登录接口仍要登录", "HEAD", "/admin-api/system/open", map[string]string{"tenant-id": "1"}, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"HEAD 忽略租户接口仍要登录", "HEAD", "/admin-api/system/ignore", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"HEAD 登录后仍忽略租户", "HEAD", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"ignore(@TenantIgnore 接口)","visiting":false},"msg":""}`},
		{"HEAD 权限码同 GET", "HEAD", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer tenant"}, `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"HEAD 有权限", "HEAD", "/admin-api/system/guarded", map[string]string{"Authorization": "Bearer admin"}, `{"code":0,"data":{"scope":"tenant(1)","visiting":false},"msg":""}`},
		{"HEAD 按路径放行的接口免登录", "HEAD", "/admin-api/system/public/a/b", nil, `{"code":0,"data":{"scope":"ignore(@TenantIgnore 接口)","visiting":false},"msg":""}`},
		{"HEAD 按路径放行仍查跨租户", "HEAD", "/admin-api/system/public/a", map[string]string{"Authorization": "Bearer admin", "tenant-id": "2"}, `{"code":403,"data":null,"msg":"您无权访问该租户的数据"}`},
		{"HEAD 按路径放行仍校验租户", "HEAD", "/admin-api/system/public-tenant", nil, `{"code":400,"data":null,"msg":"请求的租户标识未传递，请进行排查"}`},
		{"HEAD 按路径放行的租户无效", "HEAD", "/admin-api/system/public-tenant", map[string]string{"tenant-id": "9"}, `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`},
		// 按路径放行不限方法：匿名的其它方法也走到 MVC 的 405（Java 9be291b8 双库，e2e test_file_content.test_download_paths）
		{"按路径放行的其它方法匿名 405", "POST", "/admin-api/system/public/a", nil, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'POST' is not supported"}`},
		{"未按路径放行的其它方法仍按未登录", "PUT", "/admin-api/system/open", map[string]string{"tenant-id": "1"}, `{"code":401,"data":null,"msg":"账号未登录"}`},
		{"HEAD 不匹配非 GET 路由", "HEAD", "/admin-api/system/form", map[string]string{"Authorization": "Bearer admin"}, `{"code":405,"data":null,"msg":"请求方法不正确:Request method 'HEAD' is not supported"}`},
	}
	for _, c := range cases {
		recorder := serve(router, c.method, c.path, c.headers)
		if recorder.Code != http.StatusOK || recorder.Body.String() != c.body {
			t.Errorf("%s: HTTP %d %s", c.name, recorder.Code, recorder.Body.String())
		}
	}
	form := map[string]string{"Content-Type": "application/x-www-form-urlencoded"}
	tokenCases := []struct {
		name, method, path, body, want string
	}{
		{"表单体令牌", "POST", "/admin-api/system/form", "token=tenant", `"scope":"tenant(2)"`},
		{"查询串优先于表单体", "POST", "/admin-api/system/form?token=admin", "token=tenant", `"scope":"tenant(1)"`},
		{"空查询串参数也优先", "POST", "/admin-api/system/form?token=", "token=tenant", `"msg":"账号未登录"`},
		// FormContentFilter 在安全过滤器之前把 PUT 表单体并入参数
		{"PUT 表单体令牌", "PUT", "/admin-api/system/form", "token=tenant", `"scope":"tenant(2)"`},
	}
	for _, c := range tokenCases {
		recorder := serveBody(router, c.method, c.path, form, c.body)
		if !strings.Contains(recorder.Body.String(), c.want) {
			t.Errorf("%s: %s", c.name, recorder.Body.String())
		}
	}
	jsonBody := serveBody(router, "POST", "/admin-api/system/form", map[string]string{"Content-Type": "application/json"}, `{"token":"admin"}`)
	if !strings.Contains(jsonBody.Body.String(), `"msg":"账号未登录"`) {
		t.Errorf("JSON 请求体不是参数: %s", jsonBody.Body.String())
	}
	backend.failToken = true
	if recorder := serve(router, "GET", "/admin-api/system/ignore", map[string]string{"Authorization": "Bearer admin"}); recorder.Body.String() != `{"code":500,"data":null,"msg":"系统异常"}` {
		t.Fatalf("令牌校验故障应为系统异常: %s", recorder.Body.String())
	}
}

// TestHeadOverHTTP 经真实 HTTP 服务：HEAD 走 GET 处理器，响应头与 GET 相同（短响应的 Content-Length 也相同），没有响应体。
func TestHeadOverHTTP(t *testing.T) {
	server := httptest.NewServer(newTestRouter(&fakeBackend{tokens: map[string]*security.LoginUser{
		"admin": {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
	}}))
	defer server.Close()
	do := func(method string) (*http.Response, string) {
		request, err := http.NewRequest(method, server.URL+"/admin-api/system/ignore", nil)
		if err != nil {
			t.Fatal(err)
		}
		request.Header.Set("Authorization", "Bearer admin")
		response, err := http.DefaultClient.Do(request)
		if err != nil {
			t.Fatal(err)
		}
		defer response.Body.Close()
		body, err := io.ReadAll(response.Body)
		if err != nil {
			t.Fatal(err)
		}
		return response, string(body)
	}
	get, getBody := do(http.MethodGet)
	head, headBody := do(http.MethodHead)
	if head.StatusCode != http.StatusOK || headBody != "" || getBody == "" {
		t.Fatalf("HEAD: HTTP %d %q（GET %q）", head.StatusCode, headBody, getBody)
	}
	if head.Header.Get("Content-Type") != get.Header.Get("Content-Type") || head.ContentLength != int64(len(getBody)) {
		t.Fatalf("HEAD 响应头 %v，GET 响应头 %v", head.Header, get.Header)
	}
}

func TestCORS(t *testing.T) {
	router := newTestRouter(&fakeBackend{})
	preflight := serve(router, http.MethodOptions, "/admin-api/system/auth/login", map[string]string{
		"Origin": "http://localhost:5666", "Access-Control-Request-Method": "POST",
		"Access-Control-Request-Headers": "content-type, tenant-id",
	})
	header := preflight.Header()
	if preflight.Code != 200 || preflight.Body.Len() != 0 ||
		header.Get("Access-Control-Allow-Origin") != "http://localhost:5666" ||
		header.Get("Access-Control-Allow-Methods") != "POST" ||
		header.Get("Access-Control-Allow-Headers") != "content-type,tenant-id" ||
		header.Get("Access-Control-Allow-Credentials") != "true" || header.Get("Access-Control-Max-Age") != "" ||
		strings.Join(header.Values("Vary"), ",") != "Origin,Access-Control-Request-Method,Access-Control-Request-Headers" {
		t.Fatalf("预检响应不正确: %d %v %q", preflight.Code, header, preflight.Body.String())
	}
	actual := serve(router, http.MethodGet, "/admin-api/system/ignore", map[string]string{"Origin": "http://localhost:5666"})
	if actual.Header().Get("Access-Control-Allow-Origin") != "http://localhost:5666" || actual.Header().Get("Access-Control-Allow-Methods") != "" {
		t.Fatalf("实际请求的跨域头不正确: %v", actual.Header())
	}
	same := serve(router, http.MethodGet, "/admin-api/system/ignore", map[string]string{"Origin": "http://example.com"})
	if same.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("同源请求不应带跨域头")
	}
}

func TestObtainAuthorizationAndClientIP(t *testing.T) {
	for _, c := range [][3]string{
		{"Bearer abc ", "", "abc"}, {"", "q", "q"}, {"  ", "q", ""}, {"raw", "", "raw"}, {"x Bearer y", "", "y"},
	} {
		if got := security.ObtainAuthorization(c[0], c[1]); got != c[2] {
			t.Errorf("ObtainAuthorization(%q, %q) = %q", c[0], c[1], got)
		}
	}
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest(http.MethodGet, "/", nil)
	c.Request.RemoteAddr = "[::1]:5000"
	if ClientIP(c) != "::1" {
		t.Fatalf("连接地址: %s", ClientIP(c))
	}
	c.Request.Header.Set("X-Forwarded-For", "unknown, 10.0.0.1")
	if ClientIP(c) != "10.0.0.1" {
		t.Fatalf("代理头: %s", ClientIP(c))
	}
}
