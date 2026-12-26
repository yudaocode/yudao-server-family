package file

import (
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

// TestUploadFileParameter file 没有文件部件但有同名文本参数时报类型错误，两者都没有时才是「文件附件不能为空」；有文件部件时
// 取文件，与先后无关（用目录校验失败证明已通过 file 的绑定）。directory 有文件部件时同样报类型错误，不看同名文本。期望值是
// 固定 Java 9be291b8 的实跑返回。
func TestUploadFileParameter(t *testing.T) {
	const multipartType, formType = "multipart/form-data; boundary=b", "application/x-www-form-urlencoded"
	part := func(disposition, content string) string {
		return "--b\r\nContent-Disposition: form-data; " + disposition + "\r\n\r\n" + content + "\r\n"
	}
	const end = "--b--\r\n"
	text, file := part(`name="file"`, "x"), part(`name="file"; filename="a.txt"`, "x")
	badDirectory := part(`name="directory"`, "../x")
	mismatch := func(source string) string {
		const target = "org.springframework.web.multipart.MultipartFile"
		return "Failed to convert property value of type '" + source + "' to required type '" + target + "' for property 'file'; " +
			"Cannot convert value of type '" + source + "' to required type '" + target + "' for property 'file': " +
			"no matching editors or conversion strategy found"
	}
	directory, emptyName := part(`name="directory"; filename="d.txt"`, "0"), part(`name="directory"; filename=""`, "0")
	const (
		partType = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"
		isFile   = "Failed to convert property value of type '" + partType + "' to required type 'java.lang.String' for property 'directory'; Cannot convert value of type '" + partType + "' to required type 'java.lang.String' for property 'directory': no matching editors or conversion strategy found"
		twoFiles = "Failed to convert property value of type 'java.util.ArrayList' to required type 'java.lang.String' for property 'directory'; Failed to convert from type [java.util.ArrayList<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]"
	)
	for _, c := range []struct{ name, query, contentType, body, want string }{
		{"directory 是文件", "", multipartType, directory + file + end, isFile},
		{"directory 是空文件名的文件", "", multipartType, emptyName + file + end, isFile},
		{"directory 有文本也有文件", "", multipartType, badDirectory + directory + file + end, isFile},
		{"directory 有文件也有查询串", "?directory=1", multipartType, directory + file + end, isFile},
		{"两个文件 directory", "", multipartType, directory + directory + file + end, twoFiles},
		{"directory 是文件且没有 file", "", multipartType, directory + end, isFile},
		{"directory 是文件且 file 是文本", "", multipartType, directory + text + end, mismatch("java.lang.String")},
		{"directory 同时有文本和文件且 file 是文本", "", multipartType, text + badDirectory + directory + end, isFile},
		{"文本", "", multipartType, text + end, mismatch("java.lang.String")},
		{"空文本", "", multipartType, part(`name="file"`, "") + end, mismatch("java.lang.String")},
		{"两个文本", "", multipartType, text + text + end, mismatch("java.lang.String[]")},
		{"文本且目录不合法", "", multipartType, badDirectory + text + end, mismatch("java.lang.String")},
		{"查询串", "?file=x", multipartType, end, mismatch("java.lang.String")},
		{"查询串且不是 multipart", "?file=x", "application/json", "{}", mismatch("java.lang.String")},
		{"表单", "", formType, "file=x", mismatch("java.lang.String")},
		{"没有 file", "", multipartType, part(`name="other"`, "x") + end, "文件附件不能为空"},
		{"先文本后文件", "", multipartType, text + file + badDirectory + end, "文件目录不正确"},
		{"先文件后文本", "", multipartType, file + text + badDirectory + end, "文件目录不正确"},
	} {
		recorder := httptest.NewRecorder()
		ctx, _ := gin.CreateTestContext(recorder)
		ctx.Request = httptest.NewRequest("POST", "/admin-api/infra/file/upload"+c.query, strings.NewReader(c.body))
		ctx.Request.Header.Set("Content-Type", c.contentType)
		(&Handler{}).upload(ctx)
		var body struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
		}
		if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil || body.Code != 400 || body.Msg != "请求参数不正确:"+c.want {
			t.Errorf("%s：HTTP %d %s", c.name, recorder.Code, recorder.Body)
		}
	}
}

func TestResponseContentTypeDoesNotDuplicateCharset(t *testing.T) {
	if got := responseContentType("image/png"); got != "image/png;charset=UTF-8" {
		t.Fatalf("无 charset 时 = %q", got)
	}
	if got := responseContentType("image/x-os2-graphics; charset=binary"); got != "image/x-os2-graphics; charset=binary" {
		t.Fatalf("已有 charset 时 = %q", got)
	}
}
