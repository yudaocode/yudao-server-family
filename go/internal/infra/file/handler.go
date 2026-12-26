package file

import (
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"strings"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/file/filetype"
	"yudao-server-family/go/internal/infra/model"
)

// FileCreateReqVO 管理后台 - 文件创建 Request VO（前端直传后登记）。type 由服务端按文件名识别后覆盖。
type FileCreateReqVO struct {
	ConfigID *int64  `json:"configId" validate:"required" msg:"required=文件配置编号不能为空"`
	Path     *string `json:"path" validate:"required" msg:"required=文件路径不能为空"`
	Name     *string `json:"name" validate:"required" msg:"required=原文件名不能为空"`
	URL      *string `json:"url" validate:"required" msg:"required=文件 URL不能为空"`
	Type     *string `json:"type"`
	Size     *int64  `json:"size"`
}

// FilePageReqVO 管理后台 - 文件分页 Request VO（@Valid）。
type FilePageReqVO struct {
	Page       web.PageParam
	Path       *string
	Type       *string
	CreateTime web.TimeRange
}

// FileRespVO 管理后台 - 文件 Response VO。
type FileRespVO struct {
	ID         web.Long  `json:"id"`
	ConfigID   *web.Long `json:"configId"`
	Path       string    `json:"path"`
	Name       *string   `json:"name"`
	URL        string    `json:"url"`
	Type       *string   `json:"type"`
	Size       *web.Long `json:"size"`
	CreateTime web.Time  `json:"createTime"`
}

func fileRespOf(row model.File) FileRespVO {
	return FileRespVO{
		ID: web.Long(row.ID), ConfigID: web.LongPtr(row.ConfigID), Path: row.Path, Name: row.Name, URL: row.URL,
		Type: row.Type, Size: web.LongPtr(row.Size), CreateTime: web.Time(row.CreateTime),
	}
}

// FilePresignedURLRespVO 管理后台 - 文件预签名地址 Response VO。
type FilePresignedURLRespVO struct {
	ConfigID  web.Long `json:"configId"`
	UploadURL string   `json:"uploadUrl"`
	URL       string   `json:"url"`
	Path      string   `json:"path"`
}

// Handler 管理后台 - 文件存储。
//
// /app-api/infra/file 的三个接口（上传、预签名、登记）需要会员令牌，首版没有会员登录，不登记：匿名 401、管理员令牌
// 按用户类型不符 403，与 Java 的响应相同。
type Handler struct {
	service *Service
}

// NewHandler 构造文件 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。下载接口免登录、忽略租户（@PermitAll、@TenantIgnore），另由 Infra SecurityConfiguration 按路径
// `/admin-api/infra/file/*/get/**` 放行、不限方法，HEAD 同样免登录。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/infra/file/upload", web.Authenticated, h.upload,
		web.FileUpload("directory", "string"),
		web.QueryParam("directory", "string", false),
		web.Result[string]())
	routes.Handle(http.MethodGet, "/infra/file/presigned-url", web.Authenticated, h.presignedURL,
		web.QueryParam("name", "string", true),
		web.QueryParam("directory", "string", false),
		web.Result[FilePresignedURLRespVO]())
	routes.Handle(http.MethodPost, "/infra/file/create", web.Authenticated, h.create, web.JSONBody[FileCreateReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodGet, "/infra/file/get", web.RequirePermission("infra:file:query"), h.get, web.QueryParam("id", "integer", true), web.Result[FileRespVO]())
	routes.Handle(http.MethodDelete, "/infra/file/delete", web.RequirePermission("infra:file:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/file/delete-list", web.RequirePermission("infra:file:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	download := web.Access{PermitAll: true, PathPermitAll: true, TenantIgnore: true}
	routes.Handle(http.MethodGet, "/infra/file/:configId/get/*path", download, h.download, web.Download("*/*"))
	// `/{configId}/get/**` 的 `/**` 也匹配零段：没有尾斜杠的 `/{configId}/get` 同样进下载接口（路径为空，系统异常）。
	// Gin 的 `*path` 只匹配带尾斜杠的写法（RedirectTrailingSlash 已关），另登记一条
	routes.Handle(http.MethodGet, "/infra/file/:configId/get", download, h.download, web.Download("*/*"))
	routes.Handle(http.MethodGet, "/infra/file/page", web.RequirePermission("infra:file:query"), h.page,
		web.PageParams(),
		web.QueryParam("path", "string", false),
		web.QueryParam("type", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[FileRespVO]]())
}

// upload FileController#uploadFile：FileUploadReqVO 按请求参数绑定（file 必填，directory 须是合法目录）。file 只有同名的
// 文本参数（表单或查询串）、directory 有文件部件时，Spring 报类型错误，先于其它校验；directory 同时有文本和文件部件时，先报 directory。
func (h *Handler) upload(c *gin.Context) {
	directory, _ := web.ParamsOf(c).String("directory")
	file := web.FormFile(c, "file")
	texts := web.ParamsOf(c).All("file")
	directories := web.FormFiles(c, "directory")
	directoryTexts := web.ParamsOf(c).All("directory")
	switch {
	case len(directoryTexts) > 0 && len(directories) == 1:
		web.Fail(c, propertyMismatch("directory", web.UploadedFileType, "java.lang.String"))
		return
	case len(directoryTexts) > 0 && len(directories) > 1:
		web.Fail(c, exception.InvalidParam("Failed to convert property value of type 'java.util.ArrayList' to required type "+
			"'java.lang.String' for property 'directory'; Failed to convert from type [java.util.ArrayList<?>] to type "+
			"[@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]"))
		return
	case file == nil && len(texts) > 0:
		source := "java.lang.String"
		if len(texts) > 1 {
			source += "[]"
		}
		web.Fail(c, propertyMismatch("file", source, "org.springframework.web.multipart.MultipartFile"))
		return
	case len(directories) == 1:
		web.Fail(c, propertyMismatch("directory", web.UploadedFileType, "java.lang.String"))
		return
	case len(directories) > 1:
		web.Fail(c, exception.InvalidParam("Failed to convert property value of type 'java.util.ArrayList' to required type "+
			"'java.lang.String' for property 'directory'; Failed to convert from type [java.util.ArrayList<?>] to type "+
			"[@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]"))
		return
	case file == nil:
		web.Fail(c, exception.InvalidParam("文件附件不能为空"))
		return
	case !isDirectoryValid(directory):
		web.Fail(c, exception.InvalidParam("文件目录不正确"))
		return
	}
	content, err := file.Open()
	if err != nil {
		web.Fail(c, err)
		return
	}
	defer content.Close()
	url, err := h.service.CreateFile(c.Request.Context(), web.Operator(c),
		Upload{Name: file.Filename, Size: file.Size, Content: content}, directory)
	web.Respond(c, url, err)
}

// propertyMismatch 表单对象的字段没有可用的类型转换时，Spring TypeMismatchException 的文案。
func propertyMismatch(property, source, target string) error {
	return exception.InvalidParam(fmt.Sprintf("Failed to convert property value of type '%[2]s' to required type '%[3]s' for "+
		"property '%[1]s'; Cannot convert value of type '%[2]s' to required type '%[3]s' for property '%[1]s': no matching "+
		"editors or conversion strategy found", property, source, target))
}

func (h *Handler) presignedURL(c *gin.Context) {
	params := web.ParamsOf(c)
	name, err := params.RequiredString("name")
	if err != nil {
		web.Fail(c, err)
		return
	}
	directory, _ := params.String("directory")
	resp, err := h.service.PresignPutURL(c.Request.Context(), name, directory)
	web.Respond(c, resp, err)
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[FileCreateReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateFileRecord(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetFile(c.Request.Context(), id)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp := fileRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteFile(c.Request.Context(), id, web.Operator(c)))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && ids.Empty() {
		err = web.ErrSelectByIDsEmpty // FileServiceImpl#deleteFileList 先 selectByIds
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteFileList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
}

func (h *Handler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &FilePageReqVO{
		Page: b.Page(true), Path: b.String("path"), Type: b.String("type"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetFilePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

var errDownloadPathMissing = errors.New("结尾的 path 路径必须传递")

// download FileController#getFileContent：路径取原始请求 URI 里第一个 `/get/` 之后的部分，按 HttpUtils#decodeUrlPath
// 解码（`+` 保持字面）。路径为空或解码失败按系统异常；路径不合法返回「文件路径不正确」；文件不存在返回 HTTP 404、
// 空响应体；否则按 FileTypeUtils#writeAttachment 输出。
func (h *Handler) download(c *gin.Context) {
	configID, err := web.ParamsFromQuery(url.Values{"configId": {c.Param("configId")}}.Encode()).RequiredLong("configId")
	if err != nil {
		web.Fail(c, err)
		return
	}
	requestURI, _, _ := strings.Cut(c.Request.RequestURI, "?")
	_, rawPath, _ := strings.Cut(requestURI, "/get/")
	if rawPath == "" {
		web.Fail(c, errDownloadPathMissing)
		return
	}
	path, err := decodeURLPath(rawPath)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	content, err := h.service.OpenFile(ctx, configID, path)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if content == nil {
		slog.Warn("文件不存在", "configId", configID, "path", path)
		c.Status(http.StatusNotFound)
		return
	}
	defer content.Close()
	file, err := h.service.GetFileByConfigIDAndPath(ctx, configID, path)
	if err != nil {
		web.Fail(c, err)
		return
	}
	filename := getName(path)
	if file != nil && file.Name != nil && *file.Name != "" {
		filename = *file.Name
	}
	writeAttachment(c, filename, content)
}

// writeAttachment FileTypeUtils#writeAttachment：类型按头部内容与文件名识别，内容本身是 SVG、HTML、XML 等可执行脚本
// 的类型时以内容为准；普通图片 inline，其它 attachment，可执行脚本的类型另加 `Content-Security-Policy: sandbox`。
// Content-Type 带 `;charset=UTF-8`：server.servlet.encoding.force 让过滤器先设响应编码，Tomcat 给所有类型补上。
// 流式输出，不设 Content-Length、Accept-Ranges，不支持 Range（带 Range 也返回完整内容）。
func writeAttachment(c *gin.Context, filename string, content io.Reader) {
	head, err := io.ReadAll(io.LimitReader(content, filetype.DetectLimit))
	if err != nil {
		web.Fail(c, err)
		return
	}
	mimeType := filetype.Detect(head, &filename)
	if contentType := filetype.Detect(head, nil); !filetype.IsScriptable(mimeType) && filetype.IsScriptable(contentType) {
		mimeType = contentType
	}
	header := c.Writer.Header()
	header.Set("Content-Type", responseContentType(mimeType))
	header.Set("X-Content-Type-Options", "nosniff")
	if filetype.IsImage(mimeType) && !filetype.IsScriptable(mimeType) {
		header.Set("Content-Disposition", contentDisposition("inline", filename))
	} else {
		header.Set("Content-Disposition", contentDisposition("attachment", filename))
		if filetype.IsScriptable(mimeType) {
			header.Set("Content-Security-Policy", "sandbox")
		}
	}
	c.Status(http.StatusOK)
	if _, err := c.Writer.Write(head); err != nil {
		return
	}
	if _, err := io.Copy(c.Writer, content); err != nil {
		slog.Warn("输出文件中断", "error", err)
	}
}

// responseContentType 对齐 CharacterEncodingFilter：已有 charset 参数时不重复追加。
func responseContentType(mimeType string) string {
	if strings.Contains(strings.ToLower(mimeType), "charset=") {
		return mimeType
	}
	return mimeType + ";charset=UTF-8"
}

// contentDisposition FileTypeUtils#buildContentDisposition：`类型;filename="退化文件名";filename*=UTF-8”编码文件名`
// （分号后没有空格）。
func contentDisposition(dispositionType, filename string) string {
	return dispositionType + `;filename="` + fallbackFilename(filename) + `";filename*=UTF-8''` + encodeURLPathSegment(filename)
}

// fallbackFilename FileTypeUtils#buildFallbackFilename：空时为 download；逐个 UTF-16 字符处理，`"` 与 `\` 前加 `\`，
// 可打印 ASCII 原样，其余换成 `_`（增补平面字符是两个 `_`）。
func fallbackFilename(filename string) string {
	if filename == "" {
		return "download"
	}
	var builder strings.Builder
	for _, r := range filename {
		switch {
		case r == '"' || r == '\\':
			builder.WriteByte('\\')
			builder.WriteRune(r)
		case r >= 0x20 && r <= 0x7E:
			builder.WriteRune(r)
		case r > 0xFFFF:
			builder.WriteString("__")
		default:
			builder.WriteByte('_')
		}
	}
	return builder.String()
}
