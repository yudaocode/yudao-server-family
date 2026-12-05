package web

import (
	"errors"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/url"
	"os"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
)

// multipart/form-data 请求体按 Servlet 参数解析的上限，取固定 Java 的实际配置：
// application.yaml 的 spring.servlet.multipart（max-request-size 32MB、max-file-size 16MB，后者对每个部分生效），
// Tomcat 10.1.55 Connector 默认的 maxPartCount 50、maxPartHeaderSize 512、maxPostSize 2 MiB（只算文本字段）。
const (
	multipartMaxRequestBytes = 32 << 20
	multipartMaxItemBytes    = 16 << 20
	multipartMaxParts        = 50
	multipartMaxHeaderBytes  = 512
	multipartMaxPostSize     = 2 << 20
)

const multipartFormKey = "yudao.multipartForm"

var errMultipartLimit = errors.New("multipart 请求超出限制")

// multipartForm 一次请求解析出的 multipart 内容（只取合法的顶层表单部件，见 read）：没有 filename 的部分是参数
// （Tomcat getSubmittedFileName() == null），
// 有 filename 的部分（包括 filename=""）写入临时文件，留给上传类接口读取；请求结束时由 Authenticate 删除。
type multipartForm struct {
	values url.Values
	files  []*multipartFile
	err    error
}

// multipartFile 写入临时文件的文件部分。
type multipartFile struct {
	field    string
	filename string
	path     string
	size     int64
}

// multipartFormOf 解析并缓存本次请求的 multipart 内容（只解析一次）。请求不是 multipart/form-data 时返回 nil；
// 解析失败或超出上限时 err 非空、不含任何参数（Tomcat 记下失败原因后参数只剩查询串），已写的临时文件立即删除。
func multipartFormOf(c *gin.Context) *multipartForm {
	if value, ok := c.Get(multipartFormKey); ok {
		form, _ := value.(*multipartForm)
		return form
	}
	var form *multipartForm
	if mediaType, _, err := mime.ParseMediaType(c.GetHeader("Content-Type")); err == nil && mediaType == "multipart/form-data" {
		form = parseMultipart(c.Request)
	}
	c.Set(multipartFormKey, form)
	return form
}

// multipartFailure 对应 Spring DispatcherServlet#checkMultipart（StandardServletMultipartResolver 立即解析）：
// multipart/form-data 请求解析失败时，在查找处理器之前报错；之前的过滤器（认证 401、TenantSecurityWebFilter）照常
// 先执行，之后的 405、404、切换租户校验和处理器都不再执行。StandardMultipartHttpServletRequest#handleParseFailure
// 把超限类错误（整包大小、单个部件大小、部件数、部件头、文本字段合计）转成 MaxUploadSizeExceededException，
// GlobalExceptionHandler 返回 400「上传文件过大，请调整后重试」；其它格式错误是 MultipartException，按系统异常。
//
// Java 在文本字段合计超过 maxPostSize 时保留已经加入的字段（过滤器能读到排在前面的 token），这里一律没有请求体参数，
// 见 go/AGENTS.md。
func multipartFailure(c *gin.Context) error {
	form := multipartFormOf(c)
	if form == nil || form.err == nil {
		return nil
	}
	var tooLarge *http.MaxBytesError
	if errors.Is(form.err, errMultipartLimit) || errors.As(form.err, &tooLarge) {
		return exception.Of(exception.BadRequest.Code, "上传文件过大，请调整后重试")
	}
	return fmt.Errorf("multipart 请求解析失败: %w", form.err)
}

// cleanupMultipart 删除本次请求解析 multipart 时写下的临时文件。
func cleanupMultipart(c *gin.Context) {
	if value, ok := c.Get(multipartFormKey); ok {
		if form, _ := value.(*multipartForm); form != nil {
			form.removeFiles()
		}
	}
}

func parseMultipart(r *http.Request) *multipartForm {
	// FileItemIteratorImpl#init：声明的长度超过整包上限时不解析，直接失败；长度未知（分块）时由下面的流式上限兜底
	if r.ContentLength > multipartMaxRequestBytes {
		return &multipartForm{err: errMultipartLimit}
	}
	r.Body = http.MaxBytesReader(nil, r.Body, multipartMaxRequestBytes)
	form := &multipartForm{values: url.Values{}}
	reader, err := r.MultipartReader()
	if err == nil {
		err = form.read(reader)
	}
	if err != nil {
		form.removeFiles()
		return &multipartForm{err: err}
	}
	return form
}

// read 逐个读取部件。只有合法的顶层表单部件（formDataPart：`form-data` 开头且带 name）是参数或文件，其余部件
// （没有 Content-Disposition、`attachment`、没有 name）跳过、不计部件数，与 Tomcat FileItemIteratorImpl#findNextItem
// 一致；部件头的大小上限对所有部件生效。带 name、Content-Type 为 multipart/mixed 的部件在 Tomcat 里展开为同名的
// 多个文件，这里不支持，整个跳过（不是参数，也不留文件）。
func (f *multipartForm) read(reader *multipart.Reader) error {
	var postSize int64
	for count := 0; ; {
		// 原样读取部分内容，不做 quoted-printable 解码（Tomcat 按字节取值）
		part, err := reader.NextRawPart()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
		if headerBytes(part) > multipartMaxHeaderBytes {
			return errMultipartLimit
		}
		name, filename, isFile, ok := formDataPart(part.Header.Get("Content-Disposition"))
		if !ok || strings.HasPrefix(strings.ToLower(part.Header.Get("Content-Type")), "multipart/mixed") {
			continue
		}
		if count >= multipartMaxParts {
			return errMultipartLimit
		}
		count++
		limited := io.LimitReader(part, multipartMaxItemBytes+1)
		if isFile {
			if err := f.saveFile(name, filename, limited); err != nil {
				return err
			}
			continue
		}
		value, err := io.ReadAll(limited)
		if err != nil {
			return err
		}
		postSize += int64(len(name)) + 1 + int64(len(value)) + 1
		if len(value) > multipartMaxItemBytes || postSize > multipartMaxPostSize {
			return errMultipartLimit
		}
		f.values.Add(name, string(value))
	}
}

// headerBytes 部分头的近似字节数（`名称: 值\r\n`）。
func headerBytes(part *multipart.Part) int {
	size := 0
	for key, values := range part.Header {
		for _, value := range values {
			size += len(key) + 2 + len(value) + 2
		}
	}
	return size
}

func (f *multipartForm) saveFile(field, filename string, content io.Reader) error {
	file, err := os.CreateTemp("", "yudao-multipart-*")
	if err != nil {
		return err
	}
	saved := &multipartFile{field: field, filename: filename, path: file.Name()}
	f.files = append(f.files, saved)
	saved.size, err = io.Copy(file, content)
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err == nil && saved.size > multipartMaxItemBytes {
		err = errMultipartLimit
	}
	return err
}

func (f *multipartForm) removeFiles() {
	for _, file := range f.files {
		_ = os.Remove(file.path)
	}
	f.files = nil
}
