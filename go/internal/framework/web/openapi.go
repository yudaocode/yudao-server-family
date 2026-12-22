package web

import (
	"encoding/json"
	"fmt"
	"net/http"
	"reflect"
	"regexp"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/swaggo/swag/v2"

	"yudao-server-family/go/internal/framework/apilog"
	javaJSON "yudao-server-family/go/internal/framework/common/util/json"
)

// OpenAPI 在登记路由时收集文档，不扫描源文件，不依赖部署目录。
type OpenAPI struct {
	parser  *swag.Parser
	paths   map[string]gin.H
	schemas gin.H
	types   map[string]reflect.Type
}

func NewOpenAPI() *OpenAPI {
	return &OpenAPI{swag.New(), make(map[string]gin.H), gin.H{}, make(map[string]reflect.Type)}
}

func (g RouteGroup) WithOpenAPI(doc *OpenAPI) RouteGroup {
	g.doc = doc
	return g
}

// OperationOption 只在文档开启时展开，参数按 swaggo 的 @Param 规则解析。
type OperationOption func(*operation)

type operation struct {
	doc    *OpenAPI
	op     *swag.OperationV3
	fields gin.H
}

func (o *operation) param(name, in, typ string, required bool) {
	if err := o.op.ParseParamComment(fmt.Sprintf("%s %s %s %t %q", name, in, typ, required, name), nil); err != nil {
		panic(err)
	}
}

func QueryParam(name, typ string, required bool) OperationOption {
	return func(o *operation) { o.param(name, "query", typ, required) }
}

func PageParams() OperationOption {
	return func(o *operation) {
		o.param("pageNo", "query", "integer", false)
		o.param("pageSize", "query", "integer", false)
	}
}

func content(media string, schema gin.H) gin.H {
	return gin.H{media: gin.H{"schema": schema}}
}

func JSONBody[T any]() OperationOption {
	return func(o *operation) {
		o.fields["requestBody"] = gin.H{"required": true, "content": content("application/json", o.doc.schema(reflect.TypeFor[T]()))}
	}
}

func FileUpload(field, typ string) OperationOption {
	return func(o *operation) {
		schema := gin.H{"type": "object", "required": []string{"file"}, "properties": gin.H{"file": gin.H{"type": "string", "format": "binary"}, field: gin.H{"type": typ}}}
		o.fields["requestBody"] = gin.H{"required": true, "content": content("multipart/form-data", schema)}
	}
}

func RawBody(required bool) OperationOption {
	return func(o *operation) {
		o.fields["requestBody"] = gin.H{"required": required, "content": content("*/*", gin.H{})}
	}
}

func WebSocketHandshake() OperationOption {
	return func(o *operation) {
		o.fields["summary"] = "WebSocket 握手"
		o.fields["responses"] = gin.H{"101": gin.H{"description": "切换到 WebSocket 协议"}}
	}
}

func EventStream() OperationOption {
	return func(o *operation) {
		o.fields["responses"] = gin.H{"200": gin.H{"description": "SSE 事件流", "content": content("text/event-stream", gin.H{"type": "string"})}}
	}
}

// Download 成功时返回文件，失败时仍是统一响应。
func Download(media string) OperationOption {
	return func(o *operation) {
		o.fields["responses"] = gin.H{"200": gin.H{"description": "文件内容", "content": content(media, gin.H{"type": "string", "format": "binary"})}}
	}
}

// JSONResponse 不套统一响应的接口，如验证码。
func JSONResponse[T any]() OperationOption {
	return func(o *operation) {
		o.fields["responses"] = gin.H{"200": gin.H{"description": "请求结果", "content": content("application/json", o.doc.schema(reflect.TypeFor[T]()))}}
	}
}

func Result[T any]() OperationOption {
	return func(o *operation) {
		data := o.doc.schema(reflect.TypeFor[T]())
		schema := gin.H{"type": "object", "properties": gin.H{"code": gin.H{"type": "integer"}, "msg": gin.H{"type": "string"}, "data": data}}
		o.fields["responses"] = gin.H{"200": gin.H{"description": "统一响应", "content": content("application/json", schema)}}
	}
}

var (
	importPath   = regexp.MustCompile(`[\w.~-]+/`)
	notInSchemas = regexp.MustCompile(`[^A-Za-z0-9._-]+`)
)

// OpenAPI 组件名只允许字母、数字、点、下划线和连字符。泛型的类型参数去掉导入路径，
// web.PageResult[yudao-server-family/go/…/role.RoleRespVO] 写成 web.PageResult_role.RoleRespVO。
func schemaName(t reflect.Type) string {
	return strings.Trim(notInSchemas.ReplaceAllString(importPath.ReplaceAllString(t.String(), ""), "_"), "_")
}

// 按绑定用的 json、validate 标签构造组件。先登记再展开字段，菜单 children 等递归引用同一个组件。
func (d *OpenAPI) schema(t reflect.Type) gin.H {
	if t.Kind() == reflect.Pointer {
		return d.schema(t.Elem())
	}
	switch t {
	case reflect.TypeFor[Long](), reflect.TypeFor[time.Time]():
		return gin.H{"oneOf": []gin.H{{"type": "integer", "format": "int64"}, {"type": "string"}}}
	case reflect.TypeFor[javaJSON.Value]():
		return gin.H{"type": "object"}
	case reflect.TypeFor[Time]():
		return gin.H{"type": "integer", "format": "int64", "description": "毫秒时间戳"}
	case reflect.TypeFor[LocalDate]():
		return gin.H{"type": "string", "format": "date"}
	case reflect.TypeFor[json.Number]():
		return gin.H{"type": "number"}
	case reflect.TypeFor[json.RawMessage]():
		return gin.H{}
	}
	switch t.Kind() {
	case reflect.Bool:
		return gin.H{"type": "boolean"}
	case reflect.String:
		return gin.H{"type": "string"}
	case reflect.Float32, reflect.Float64:
		return gin.H{"type": "number"}
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64, reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64:
		return gin.H{"type": "integer"}
	case reflect.Array, reflect.Slice:
		return gin.H{"type": "array", "items": d.schema(t.Elem())}
	case reflect.Map:
		return gin.H{"type": "object", "additionalProperties": d.schema(t.Elem())}
	case reflect.Struct:
		name := schemaName(t)
		ref := gin.H{"$ref": "#/components/schemas/" + name}
		if known, ok := d.types[name]; ok {
			if known != t {
				panic(fmt.Sprintf("接口文档的组件重名：%s 与 %s 都是 %s", known.PkgPath(), t.PkgPath(), name))
			}
			return ref
		}
		props := gin.H{}
		model := gin.H{"type": "object", "properties": props}
		d.types[name] = t
		d.schemas[name] = model
		var required []string
		for _, f := range reflect.VisibleFields(t) {
			key, _, _ := strings.Cut(f.Tag.Get("json"), ",")
			if !f.IsExported() || key == "-" || key == "" {
				continue
			}
			props[key] = d.schema(f.Type)
			// 嵌套对象先以 XxxRaw 保留原文、再解析到同名的 Xxx（DecodeNestedJSON、DecodeNestedArray），文档写解析后的结构
			if name, ok := strings.CutSuffix(f.Name, "Raw"); ok && f.Type == reflect.TypeFor[json.RawMessage]() {
				if parsed, ok := t.FieldByName(name); ok {
					props[key] = d.schema(parsed.Type)
				}
			}
			check, _, _ := strings.Cut(f.Tag.Get("validate"), ",")
			if check == "required" || check == "notblank" || check == "notempty" {
				required = append(required, key)
			}
		}
		if len(required) > 0 {
			model["required"] = required
		}
		return ref
	}
	return gin.H{}
}

// Add 同时用于普通 API 和直接登记在 Gin 上的流式接口。
func (d *OpenAPI) Add(method, path string, access Access, opts ...OperationOption) {
	op := swag.NewOperationV3(d.parser)
	fields := gin.H{"summary": method + " " + path, "responses": gin.H{"200": gin.H{"description": "请求结果"}}}
	o := operation{d, op, fields}
	if meta, ok := apilog.LookupRoute(method, path); ok {
		fields["summary"] = meta.Name
		fields["tags"] = []string{meta.Module}
	}
	if !access.PermitAll {
		fields["security"] = []gin.H{{"bearerAuth": []string{}}}
	}
	if len(access.Permissions) > 0 {
		fields["x-permissions"] = access.Permissions
	}
	if !access.TenantIgnore {
		o.param("tenant-id", "header", "integer", access.PermitAll)
	}
	parts := strings.Split(path, "/")
	for i, part := range parts {
		if strings.HasPrefix(part, ":") || strings.HasPrefix(part, "*") {
			parts[i] = "{" + part[1:] + "}"
			typ := "string"
			if strings.HasSuffix(part, "Id") {
				typ = "integer"
			}
			o.param(part[1:], "path", typ, true)
		}
	}
	for _, opt := range opts {
		opt(&o)
	}
	if len(op.Parameters) > 0 {
		fields["parameters"] = op.Parameters
	}
	path = strings.Join(parts, "/")
	if d.paths[path] == nil {
		d.paths[path] = gin.H{}
	}
	d.paths[path][strings.ToLower(method)] = fields
}

// Register 只开放 JSON，走 Gin 的全局中间件，不要求登录或指定租户。
func (d *OpenAPI) Register(router gin.IRoutes) {
	data, err := json.Marshal(gin.H{"openapi": "3.1.0", "info": gin.H{"title": "芋道 System & Infra", "version": "1.0"}, "paths": d.paths,
		"components": gin.H{"schemas": d.schemas, "securitySchemes": gin.H{"bearerAuth": gin.H{"type": "http", "scheme": "bearer"}}}})
	if err != nil {
		panic(err)
	}
	router.GET("/v3/api-docs", func(c *gin.Context) { c.Data(http.StatusOK, "application/json; charset=utf-8", data) })
}
