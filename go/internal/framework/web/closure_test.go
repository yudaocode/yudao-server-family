package web

import (
	"bytes"
	"fmt"
	"log/slog"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/security"
)

func TestAntMatch(t *testing.T) {
	cases := []struct {
		pattern, path string
		want          bool
	}{
		{"/admin-api/a/b", "/admin-api/a/b", true},
		{"/admin-api/a/b", "/admin-api/a/b/", false},
		{"/admin-api/a/b/", "/admin-api/a/b", false},
		{"/admin-api/a/b", "/admin-api//a/b", true},
		{"/admin-api/a/b", "admin-api/a/b", false},
		{"/admin-api/a/b", "/admin-api/a", false},
		{"/admin-api/a/:id", "/admin-api/a/1", true},
		{"/admin-api/a/:id", "/admin-api/a/1/", false},
		{"/admin-api/a/*rest", "/admin-api/a/x/y/", true},
	}
	for _, c := range cases {
		if got := antMatch(c.pattern, c.path); got != c.want {
			t.Errorf("antMatch(%q, %q) = %v", c.pattern, c.path, got)
		}
	}
}

func closureBackend() *fakeBackend {
	return &fakeBackend{
		tokens: map[string]*security.LoginUser{
			"admin":  {ID: 1, UserType: enums.UserTypeAdmin, TenantID: 1},
			"tenant": {ID: 2, UserType: enums.UserTypeAdmin, TenantID: 2},
			"member": {ID: 3, UserType: enums.UserTypeMember, TenantID: 1},
			"stale":  {ID: 4, UserType: enums.UserTypeAdmin, TenantID: 9},
		},
		permissions: map[int64][]string{1: {"system:user:query", security.VisitTenantPermission}},
		invalid:     map[int64]error{9: exception.Of(1002015002, "名字为【过期】的租户已过期")},
	}
}

// TestTrailingSlashAndNonAPIVisit 免租户路径按 AntPathMatcher 字面匹配（尾斜杠不等价）；非 API 路径的未匹配请求
// 不过 TenantSecurityWebFilter，但仍过全局的 TenantVisitContextInterceptor，权限按 tenant-id 请求头的租户判定。
func TestTrailingSlashAndNonAPIVisit(t *testing.T) {
	router := newTestRouter(closureBackend())
	notFound := func(path string) string {
		return `{"code":404,"data":null,"msg":"请求地址不存在:` + strings.TrimPrefix(path, "/") + `"}`
	}
	const (
		visitDenied = `{"code":403,"data":null,"msg":"您无权切换租户"}`
		expired     = `{"code":1002015002,"data":null,"msg":"名字为【过期】的租户已过期"}`
		systemError = `{"code":500,"data":null,"msg":"系统异常"}`
	)
	bearer := func(token string, pairs ...string) map[string]string {
		headers := map[string]string{"Authorization": "Bearer " + token}
		for i := 0; i+1 < len(pairs); i += 2 {
			headers[pairs[i]] = pairs[i+1]
		}
		return headers
	}
	cases := []struct {
		name, method, path string
		headers            map[string]string
		body               string
	}{
		{"免租户路径照常忽略", "GET", "/admin-api/system/ignore", bearer("stale"), `{"code":0,"data":{"scope":"ignore(@TenantIgnore 接口)","visiting":false},"msg":""}`},
		{"尾斜杠不算免租户路径", "GET", "/admin-api/system/ignore/", bearer("stale"), expired},
		{"尾斜杠匿名", "GET", "/admin-api/system/ignore/", nil, `{"code":401,"data":null,"msg":"账号未登录"}`},
		// NoResourceFoundException 的资源路径去掉首尾 `/`（Java 实跑）
		{"尾斜杠有效租户", "GET", "/admin-api/system/ignore/", bearer("admin"), notFound("/admin-api/system/ignore")},
		{"非 API 无切换", "GET", "/other", bearer("stale"), notFound("/other")},
		{"非 API 切换无权限", "GET", "/other", bearer("tenant", "tenant-id", "2", "visit-tenant-id", "1"), visitDenied},
		{"非 API 切换有权限", "GET", "/other", bearer("admin", "tenant-id", "1", "visit-tenant-id", "2"), notFound("/other")},
		{"非 API 任何方法都过切换校验", "POST", "/other", bearer("tenant", "tenant-id", "2", "visit-tenant-id", "1"), visitDenied},
		{"非 API 按请求头租户判定权限", "GET", "/other", bearer("admin", "tenant-id", "2", "visit-tenant-id", "3"), visitDenied},
		{"非 API 切换到请求头租户本身", "GET", "/other", bearer("tenant", "tenant-id", "1", "visit-tenant-id", "1"), notFound("/other")},
		{"非 API 没有租户头", "GET", "/other", bearer("admin", "visit-tenant-id", "2"), systemError},
		{"非 API 不比对用户类型", "GET", "/other", bearer("member"), notFound("/other")},
		{"会员令牌访问管理端", "GET", "/admin-api/none", bearer("member"), `{"code":403,"data":null,"msg":"没有该操作权限"}`},
		{"排除路径本身不切换", "GET", "/admin-api/system/auth", bearer("tenant", "visit-tenant-id", "1"), notFound("/admin-api/system/auth")},
		{"排除路径的近似前缀照常切换", "GET", "/admin-api/system/authx", bearer("tenant", "visit-tenant-id", "1"), visitDenied},
	}
	for _, c := range cases {
		recorder := serve(router, c.method, c.path, c.headers)
		if recorder.Code != http.StatusOK || recorder.Body.String() != c.body {
			t.Errorf("%s: HTTP %d %s", c.name, recorder.Code, recorder.Body.String())
		}
	}
}

type multipartField struct {
	name, filename, value string
	file                  bool
}

func multipartBody(t *testing.T, fields ...multipartField) (string, string) {
	t.Helper()
	var buffer bytes.Buffer
	writer := multipart.NewWriter(&buffer)
	for _, field := range fields {
		var part interface{ Write([]byte) (int, error) }
		var err error
		if field.file {
			header := make(map[string][]string)
			header["Content-Disposition"] = []string{fmt.Sprintf(`form-data; name=%q; filename=%q`, field.name, field.filename)}
			part, err = writer.CreatePart(header)
		} else {
			part, err = writer.CreateFormField(field.name)
		}
		if err != nil {
			t.Fatal(err)
		}
		_, _ = part.Write([]byte(field.value))
	}
	_ = writer.Close()
	return writer.FormDataContentType(), buffer.String()
}

// TestMultipartTokenParameter 固定 Java 启用 Servlet multipart：没有 filename 的部分是参数，Tomcat 对任何方法都解析，
// 查询串优先；超出 Tomcat/Spring 的上限时没有请求体参数；临时文件在请求结束后删除。
func TestMultipartTokenParameter(t *testing.T) {
	tempDir := t.TempDir()
	t.Setenv("TMPDIR", tempDir)
	router := newTestRouter(closureBackend())
	text := func(name, value string) multipartField { return multipartField{name: name, value: value} }
	file := func(name, filename, value string) multipartField {
		return multipartField{name: name, filename: filename, value: value, file: true}
	}
	many := make([]multipartField, 0, multipartMaxParts+1)
	for i := 0; i < multipartMaxParts; i++ {
		many = append(many, text(fmt.Sprintf("f%d", i), "x"))
	}
	cases := []struct {
		name, method, path string
		fields             []multipartField
		want               string
	}{
		{"文本字段令牌", "POST", "/admin-api/system/form", []multipartField{text("token", "tenant")}, `"scope":"tenant(2)"`},
		{"PUT 同样解析", "PUT", "/admin-api/system/form", []multipartField{text("token", "tenant")}, `"scope":"tenant(2)"`},
		{"查询串优先", "POST", "/admin-api/system/form?token=admin", []multipartField{text("token", "tenant")}, `"scope":"tenant(1)"`},
		{"文件部分不是参数", "POST", "/admin-api/system/form", []multipartField{file("token", "a.txt", "tenant")}, `"msg":"账号未登录"`},
		{"空文件名也是文件", "POST", "/admin-api/system/form", []multipartField{file("token", "", "tenant")}, `"msg":"账号未登录"`},
		{"文件与文本同时存在", "POST", "/admin-api/system/form", []multipartField{file("upload", "a.txt", "data"), text("token", "tenant")}, `"scope":"tenant(2)"`},
		{"部分数刚好到上限", "POST", "/admin-api/system/form", append(append([]multipartField{}, many[:multipartMaxParts-1]...), text("token", "tenant")), `"scope":"tenant(2)"`},
		{"部分数超过上限", "POST", "/admin-api/system/form", append(append([]multipartField{}, many...), text("token", "tenant")), `"msg":"账号未登录"`},
		{"文本超过 maxPostSize", "POST", "/admin-api/system/form", []multipartField{file("upload", "a.txt", "data"), text("big", strings.Repeat("x", multipartMaxPostSize)), text("token", "tenant")}, `"msg":"账号未登录"`},
	}
	for _, c := range cases {
		contentType, body := multipartBody(t, c.fields...)
		recorder := serveBody(router, c.method, c.path, map[string]string{"Content-Type": contentType}, body)
		if !strings.Contains(recorder.Body.String(), c.want) {
			t.Errorf("%s: %s", c.name, recorder.Body.String())
		}
		if left, _ := filepath.Glob(filepath.Join(tempDir, "yudao-multipart-*")); len(left) > 0 {
			t.Errorf("%s: 临时文件没有删除: %v", c.name, left)
		}
	}
	// 文件部分在请求处理期间可读（留给上传类接口），请求结束后删除
	var during []string
	probe := gin.New()
	probe.Use(Authenticate(closureBackend()))
	probe.POST("/probe", func(c *gin.Context) {
		form := multipartFormOf(c)
		for _, saved := range form.files {
			if data, err := os.ReadFile(saved.path); err == nil {
				during = append(during, saved.field+"="+string(data))
			}
		}
	})
	contentType, body := multipartBody(t, file("upload", "a.txt", "data"))
	serveBody(probe, "POST", "/probe", map[string]string{"Content-Type": contentType}, body)
	if strings.Join(during, ",") != "upload=data" {
		t.Fatalf("处理期间读到的文件: %v", during)
	}
	if left, _ := filepath.Glob(filepath.Join(tempDir, "yudao-multipart-*")); len(left) > 0 {
		t.Fatalf("请求结束后临时文件没有删除: %v", left)
	}
}

// TestBindErrorLogOmitsRawValue 数值越界、日期时间无法解析仍按系统异常，但应用日志只记字段路径与分类，不带原值。
func TestBindErrorLogOmitsRawValue(t *testing.T) {
	var logs bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
	defer slog.SetDefault(previous)

	type target struct {
		Integer *int32     `json:"integer"`
		Long    *int64     `json:"long"`
		When    *time.Time `json:"when"`
	}
	router := gin.New()
	router.POST("/x", func(c *gin.Context) {
		var body target
		if err := BindJSON(c, &body); err != nil {
			Fail(c, err)
			return
		}
		Success(c, true)
	})
	secret := strings.Repeat("9", 4096)
	for _, body := range []string{
		`{"integer":` + secret + `}`,
		`{"long":` + secret + `}`,
		`{"integer":2147483647.5}`,
		`{"long":1` + strings.Repeat("0", 400) + `.5}`,
		`{"when":"` + secret + `"}`,
		`{"when":"x` + secret + `"}`,
	} {
		logs.Reset()
		recorder := serveBody(router, "POST", "/x", map[string]string{"Content-Type": "application/json"}, body)
		if recorder.Body.String() != `{"code":500,"data":null,"msg":"系统异常"}` {
			t.Fatalf("%.40s…: %s", body, recorder.Body.String())
		}
		line := logs.String()
		if len(line) > 400 || strings.Contains(line, "99999999") || strings.Contains(line, "2147483647.5") || strings.Contains(line, "00000000") {
			t.Fatalf("日志带了原值或过长（%d 字节）: %.300s", len(line), line)
		}
		if !strings.Contains(line, "字段 ") {
			t.Fatalf("日志缺少字段路径: %s", line)
		}
	}
}
