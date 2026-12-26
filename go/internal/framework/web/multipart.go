package web

import (
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/url"
	"os"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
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

// 解析失败的固定分类。标准库 mime/multipart 的错误文本可能带请求头或正文的原文，不往外传、不进日志。
var (
	errMultipartLimit       = errors.New("multipart 请求超出限制")
	errMultipartBoundary    = errors.New("multipart 请求缺少合法的 boundary")
	errMultipartMalformed   = errors.New("multipart 请求体格式错误")
	errMultipartDisposition = errors.New("multipart 部件的 Content-Disposition 无法按 Spring ContentDisposition 解析")
)

// multipartForm 一次请求解析出的 multipart 内容（只取合法的顶层表单部件，见 read）：没有 filename 的部分是参数
// （Tomcat getSubmittedFileName() == null），
// 有 filename 的部分（包括 filename=""）写入临时文件，留给上传类接口读取；请求结束时由 Authenticate 删除。
type multipartForm struct {
	values url.Values
	// names 参数名按首次出现的顺序（Tomcat 参数表的顺序，访问日志的参数表用）。
	names []string
	files []*multipartFile
	err   error
}

// multipartFile 写入临时文件的文件部分（Tomcat 认定的文件部件）。filename 按 Spring ContentDisposition 取
// （springFilename），为 nil 时 Spring 把它当作参数，不是 MultipartFile。
type multipartFile struct {
	field    string
	filename *string
	path     string
	size     int64
}

// UploadedFile multipart 请求里带 filename 的部分，对应 Spring MultipartFile：Filename 是 getOriginalFilename()
// （StandardMultipartHttpServletRequest 按 Spring ContentDisposition 取，见 springFilename），Size 是 getSize()。
// 内容在临时文件里，请求结束时删除。
type UploadedFile struct {
	Filename string
	Size     int64
	path     string
}

// Open 打开文件内容，调用方负责关闭。
func (f *UploadedFile) Open() (*os.File, error) {
	return os.Open(f.path)
}

// FormFile 取 multipart 请求里名为 field 的第一个文件部分（StandardMultipartHttpServletRequest#getFile：只含 Spring
// 取得到文件名的部件）；不是 multipart 请求、解析失败或没有该部分时返回 nil。
func FormFile(c *gin.Context, field string) *UploadedFile {
	if files := FormFiles(c, field); len(files) > 0 {
		return files[0]
	}
	return nil
}

// FormFiles 取 multipart 请求里名为 field 的全部文件部分（MultipartHttpServletRequest#getFiles），条件同 FormFile。
func FormFiles(c *gin.Context, field string) []*UploadedFile {
	form := multipartFormOf(c)
	if form == nil || form.err != nil {
		return nil
	}
	var files []*UploadedFile
	for _, file := range form.files {
		if file.field == field && file.filename != nil {
			files = append(files, &UploadedFile{Filename: *file.filename, Size: file.size, path: file.path})
		}
	}
	return files
}

// UploadedFileType 文件部分在 Spring 类型转换错误文案里的类型名。
const UploadedFileType = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"

// OptionalFormBool 对应上传接口的 `@RequestParam(required = false) Boolean name`：有同名文件部分时
// RequestParamMethodArgumentResolver 先取文件，转不成 Boolean 报类型错误，不看同名文本；否则同 Params.OptionalBool。
func OptionalFormBool(c *gin.Context, name string) (*bool, error) {
	const target = "java.lang.Boolean"
	switch files := FormFiles(c, name); len(files) {
	case 0:
		return ParamsOf(c).OptionalBool(name)
	case 1:
		return nil, paramMismatch(name, UploadedFileType, target, "Cannot convert value of type '"+UploadedFileType+
			"' to required type '"+target+"' for property '"+name+"': PropertyEditor "+
			"[org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '"+UploadedFileType+"'")
	default:
		return nil, paramMismatch(name, "java.util.ArrayList", target, "Failed to convert from type [java.util.ArrayList<?>] "+
			"to type [@org.springframework.web.bind.annotation.RequestParam "+target+"] for value [[...]]")
	}
}

// multipartFormOf 解析并缓存本次请求的 multipart 内容（只解析一次）。Content-Type 不以 `multipart/form-data` 开头
// （不区分大小写）时返回 nil；解析失败或超出上限时 err 非空、不含任何参数（Tomcat 记下失败原因后参数只剩查询串），
// 已写的临时文件立即删除。
//
// 按前缀识别：Spring StandardServletMultipartResolver#isMultipart 按 `multipart/` 前缀认定，随后 Tomcat 再找
// boundary，所以已声明 form-data、参数畸形或缺 boundary 的请求同样走解析失败（系统异常），不当普通请求。
// 其它 multipart 类型（如顶层 multipart/mixed）不解析，见 go/AGENTS.md 第 13 节。
func multipartFormOf(c *gin.Context) *multipartForm {
	if value, ok := c.Get(multipartFormKey); ok {
		form, _ := value.(*multipartForm)
		return form
	}
	var form *multipartForm
	if contentType := c.GetHeader("Content-Type"); strings.HasPrefix(strings.ToLower(contentType), "multipart/form-data") {
		form = parseMultipart(c.Request, contentType)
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
	return form.err // 只会是上面的固定分类之一（parseMultipart 已把其它错误归为 errMultipartMalformed）
}

// cleanupMultipart 删除本次请求解析 multipart 时写下的临时文件。
func cleanupMultipart(c *gin.Context) {
	if value, ok := c.Get(multipartFormKey); ok {
		if form, _ := value.(*multipartForm); form != nil {
			form.removeFiles()
		}
	}
}

func parseMultipart(r *http.Request, contentType string) (form *multipartForm) {
	// Boundary metering runs alongside mime/multipart. Keep a malformed body from
	// escaping as a panic and clean files already written on unexpected failures.
	defer func() {
		if recover() != nil {
			if form != nil {
				form.removeFiles()
			}
			form = &multipartForm{err: errMultipartMalformed}
		}
	}()
	// FileItemIteratorImpl#init：声明的长度超过整包上限时不解析，直接失败；长度未知（分块）时由下面的流式上限兜底；
	// 之后才取 boundary，取不到时失败。Content-Type 参数用标准库解析，不合法同样按缺 boundary 处理
	if r.ContentLength > multipartMaxRequestBytes {
		return &multipartForm{err: errMultipartLimit}
	}
	_, params, err := mime.ParseMediaType(contentType)
	if err != nil || params["boundary"] == "" {
		return &multipartForm{err: errMultipartBoundary}
	}
	r.Body = http.MaxBytesReader(nil, r.Body, multipartMaxRequestBytes)
	form = &multipartForm{values: url.Values{}}
	meter := newPartHeaderMeter(r.Body, params["boundary"])
	if err := form.read(multipart.NewReader(meter, params["boundary"]), meter); err != nil {
		form.removeFiles()
		var tooLarge *http.MaxBytesError
		if !errors.Is(err, errMultipartLimit) && !errors.Is(err, errMultipartDisposition) && !errors.As(err, &tooLarge) {
			err = errMultipartMalformed
		}
		return &multipartForm{err: err}
	}
	return form
}

// read 逐个读取部件。只有合法的顶层表单部件（formDataPart：`form-data` 开头且带 name）是参数或文件，其余部件
// （没有 Content-Disposition、`attachment`、没有 name）跳过、不计部件数，与 Tomcat FileItemIteratorImpl#findNextItem
// 一致；部件头的大小上限对所有部件生效。带 name、Content-Type 为 multipart/mixed 的部件在 Tomcat 里展开为同名的
// 多个文件，这里不支持，整个跳过（不是参数，也不留文件）。
//
// Tomcat 读完全部部件后，Spring StandardMultipartHttpServletRequest#parseRequest 再对每个表单部件的
// Content-Disposition 执行 ContentDisposition#parse（springDispositionValid）；它失败时整个请求按 MultipartException
// 失败，但前提是 Tomcat 先读完、没有超限，所以这里记下第一个不合法的部件、读到结尾再报。
func (f *multipartForm) read(reader *multipart.Reader, meter *partHeaderMeter) error {
	var postSize int64
	var dispositionErr error
	for index, count := 0, 0; ; index++ {
		// 原样读取部分内容，不做 quoted-printable 解码（Tomcat 按字节取值）
		part, err := reader.NextRawPart()
		if errors.Is(err, io.EOF) {
			return dispositionErr
		}
		if err != nil {
			return err
		}
		if index >= len(meter.sizes) {
			return errMultipartMalformed
		}
		if meter.sizes[index] > multipartMaxHeaderBytes {
			return errMultipartLimit
		}
		disposition := part.Header.Get("Content-Disposition")
		name, _, isFile, ok := formDataPart(disposition)
		if !ok || strings.HasPrefix(strings.ToLower(part.Header.Get("Content-Type")), "multipart/mixed") {
			continue
		}
		if dispositionErr == nil && !springDispositionValid(disposition) {
			dispositionErr = errMultipartDisposition
		}
		if count >= multipartMaxParts {
			return errMultipartLimit
		}
		count++
		limited := io.LimitReader(part, multipartMaxItemBytes+1)
		if isFile {
			if err := f.saveFile(name, springFilename(disposition), limited); err != nil {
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
		if _, ok := f.values[name]; !ok {
			f.names = append(f.names, name)
		}
		f.values.Add(name, string(value))
	}
}

func (f *multipartForm) saveFile(field string, filename *string, content io.Reader) error {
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
