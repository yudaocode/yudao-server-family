package codegen

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"

	fwdb "yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

func init() {
	web.RegisterPattern("codegenLowerName", `^[a-z][a-z0-9]*$`)
	web.RegisterPattern("codegenClassName", `^[A-Z][A-Za-z0-9]*$`)
}

type DatabaseTableRespVO struct {
	Name    string `json:"name"`
	Comment string `json:"comment"`
}

type CodegenTablePageReqVO struct {
	Page         web.PageParam
	TableName    *string
	TableComment *string
	ClassName    *string
	CreateTime   web.TimeRange
}

type CodegenTableRespVO struct {
	ID                 web.Long  `json:"id"`
	Scene              int32     `json:"scene"`
	TableName          string    `json:"tableName"`
	TableComment       string    `json:"tableComment"`
	Remark             *string   `json:"remark"`
	ModuleName         string    `json:"moduleName"`
	BusinessName       string    `json:"businessName"`
	ClassName          string    `json:"className"`
	ClassComment       string    `json:"classComment"`
	Author             *string   `json:"author"`
	TemplateType       int32     `json:"templateType"`
	FrontType          int32     `json:"frontType"`
	ParentMenuID       *web.Long `json:"parentMenuId"`
	MasterTableID      *web.Long `json:"masterTableId"`
	SubJoinColumnID    *web.Long `json:"subJoinColumnId"`
	SubJoinMany        *bool     `json:"subJoinMany"`
	TreeParentColumnID *web.Long `json:"treeParentColumnId"`
	TreeNameColumnID   *web.Long `json:"treeNameColumnId"`
	DataSourceConfigID int64     `json:"dataSourceConfigId"`
	CreateTime         web.Time  `json:"createTime"`
	UpdateTime         web.Time  `json:"updateTime"`
}

type CodegenColumnRespVO struct {
	ID                     web.Long `json:"id"`
	TableID                web.Long `json:"tableId"`
	ColumnName             string   `json:"columnName"`
	DataType               string   `json:"dataType"`
	ColumnComment          string   `json:"columnComment"`
	Nullable               bool     `json:"nullable"`
	PrimaryKey             bool     `json:"primaryKey"`
	OrdinalPosition        int32    `json:"ordinalPosition"`
	JavaType               string   `json:"javaType"`
	JavaField              string   `json:"javaField"`
	DictType               *string  `json:"dictType"`
	Example                *string  `json:"example"`
	CreateOperation        bool     `json:"createOperation"`
	UpdateOperation        bool     `json:"updateOperation"`
	ListOperation          bool     `json:"listOperation"`
	ListOperationCondition string   `json:"listOperationCondition"`
	ListOperationResult    bool     `json:"listOperationResult"`
	HTMLType               string   `json:"htmlType"`
	CreateTime             web.Time `json:"createTime"`
}

type CodegenDetailRespVO struct {
	Table   *CodegenTableRespVO   `json:"table"`
	Columns []CodegenColumnRespVO `json:"columns"`
}

type CodegenCreateListReqVO struct {
	DataSourceConfigID *int64    `json:"dataSourceConfigId" validate:"required" msg:"required=数据源配置的编号不能为空"`
	TableNames         []*string `json:"tableNames" validate:"required" msg:"required=表名数组不能为空"`
}

// CodegenUpdateReqVO 的 table、columns 是嵌套对象（@Valid @NotNull），先保留原文再逐层解析与校验。
type CodegenUpdateReqVO struct {
	TableRaw   json.RawMessage           `json:"table"`
	ColumnsRaw json.RawMessage           `json:"columns"`
	Table      *CodegenTableSaveReqVO    `json:"-"`
	Columns    []*CodegenColumnSaveReqVO `json:"-"`
}

type CodegenTableSaveReqVO struct {
	ID                 *int64  `json:"id"`
	Scene              *int32  `json:"scene" validate:"required" msg:"required=导入类型不能为空"`
	TableName          *string `json:"tableName" validate:"required" msg:"required=表名称不能为空"`
	TableComment       *string `json:"tableComment" validate:"required" msg:"required=表描述不能为空"`
	Remark             *string `json:"remark"`
	ModuleName         *string `json:"moduleName" validate:"required,codegenLowerName" msg:"required=模块名不能为空;codegenLowerName=模块名只能由小写字母和数字组成，且不能以数字开头"`
	BusinessName       *string `json:"businessName" validate:"required,codegenLowerName" msg:"required=业务名不能为空;codegenLowerName=业务名只能由小写字母和数字组成，且不能以数字开头"`
	ClassName          *string `json:"className" validate:"required,codegenClassName" msg:"required=类名称不能为空;codegenClassName=类名称必须以大写字母开头，且只能由字母和数字组成"`
	ClassComment       *string `json:"classComment" validate:"required" msg:"required=类描述不能为空"`
	Author             *string `json:"author" validate:"required" msg:"required=作者不能为空"`
	TemplateType       *int32  `json:"templateType" validate:"required" msg:"required=模板类型不能为空"`
	FrontType          *int32  `json:"frontType" validate:"required" msg:"required=前端类型不能为空"`
	ParentMenuID       *int64  `json:"parentMenuId"`
	MasterTableID      *int64  `json:"masterTableId"`
	SubJoinColumnID    *int64  `json:"subJoinColumnId"`
	SubJoinMany        *bool   `json:"subJoinMany"`
	TreeParentColumnID *int64  `json:"treeParentColumnId"`
	TreeNameColumnID   *int64  `json:"treeNameColumnId"`
}

// Check @AssertTrue isParentMenuIdValid：管理后台场景必须选上级菜单。isSubValid、isTreeValid 把 Integer 与枚举对象比较，
// 恒为通过，不校验。
func (r *CodegenTableSaveReqVO) Check() string {
	if r.Scene != nil && *r.Scene == enums.CodegenSceneAdmin && r.ParentMenuID == nil {
		return "上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段"
	}
	return ""
}

// values updateById（NOT_NULL 策略）：只更新非 null 的属性；dataSourceConfigId 不在请求里，不修改。
func (r *CodegenTableSaveReqVO) values() map[string]any {
	values := map[string]any{}
	fwdb.SetIfNotNil(values, "scene", r.Scene)
	fwdb.SetIfNotNil(values, "table_name", r.TableName)
	fwdb.SetIfNotNil(values, "table_comment", r.TableComment)
	fwdb.SetIfNotNil(values, "remark", r.Remark)
	fwdb.SetIfNotNil(values, "module_name", r.ModuleName)
	fwdb.SetIfNotNil(values, "business_name", r.BusinessName)
	fwdb.SetIfNotNil(values, "class_name", r.ClassName)
	fwdb.SetIfNotNil(values, "class_comment", r.ClassComment)
	fwdb.SetIfNotNil(values, "author", r.Author)
	fwdb.SetIfNotNil(values, "template_type", r.TemplateType)
	fwdb.SetIfNotNil(values, "front_type", r.FrontType)
	fwdb.SetIfNotNil(values, "parent_menu_id", r.ParentMenuID)
	fwdb.SetIfNotNil(values, "master_table_id", r.MasterTableID)
	fwdb.SetIfNotNil(values, "sub_join_column_id", r.SubJoinColumnID)
	fwdb.SetIfNotNil(values, "sub_join_many", r.SubJoinMany)
	fwdb.SetIfNotNil(values, "tree_parent_column_id", r.TreeParentColumnID)
	fwdb.SetIfNotNil(values, "tree_name_column_id", r.TreeNameColumnID)
	return values
}

type CodegenColumnSaveReqVO struct {
	ID                     *int64  `json:"id"`
	TableID                *int64  `json:"tableId" validate:"required" msg:"required=表编号不能为空"`
	ColumnName             *string `json:"columnName" validate:"required" msg:"required=字段名不能为空"`
	DataType               *string `json:"dataType" validate:"required" msg:"required=字段类型不能为空"`
	ColumnComment          *string `json:"columnComment" validate:"required" msg:"required=字段描述不能为空"`
	Nullable               *bool   `json:"nullable" validate:"required" msg:"required=是否允许为空不能为空"`
	PrimaryKey             *bool   `json:"primaryKey" validate:"required" msg:"required=是否主键不能为空"`
	OrdinalPosition        *int32  `json:"ordinalPosition" validate:"required" msg:"required=排序不能为空"`
	JavaType               *string `json:"javaType" validate:"required" msg:"required=Java 属性类型不能为空"`
	JavaField              *string `json:"javaField" validate:"required" msg:"required=Java 属性名不能为空"`
	DictType               *string `json:"dictType"`
	Example                *string `json:"example"`
	CreateOperation        *bool   `json:"createOperation" validate:"required" msg:"required=是否为 Create 创建操作的字段不能为空"`
	UpdateOperation        *bool   `json:"updateOperation" validate:"required" msg:"required=是否为 Update 更新操作的字段不能为空"`
	ListOperation          *bool   `json:"listOperation" validate:"required" msg:"required=是否为 List 查询操作的字段不能为空"`
	ListOperationCondition *string `json:"listOperationCondition" validate:"required" msg:"required=List 查询操作的条件类型不能为空"`
	ListOperationResult    *bool   `json:"listOperationResult" validate:"required" msg:"required=是否为 List 查询操作的返回字段不能为空"`
	HTMLType               *string `json:"htmlType" validate:"required" msg:"required=显示类型不能为空"`
}

// values updateById（NOT_NULL 策略）：dictType、example 为 null 时不更新；tableId 照写（不校验字段是否属于该表）。
func (r *CodegenColumnSaveReqVO) values() map[string]any {
	values := map[string]any{}
	fwdb.SetIfNotNil(values, "table_id", r.TableID)
	fwdb.SetIfNotNil(values, "column_name", r.ColumnName)
	fwdb.SetIfNotNil(values, "data_type", r.DataType)
	fwdb.SetIfNotNil(values, "column_comment", r.ColumnComment)
	fwdb.SetIfNotNil(values, "nullable", r.Nullable)
	fwdb.SetIfNotNil(values, "primary_key", r.PrimaryKey)
	fwdb.SetIfNotNil(values, "ordinal_position", r.OrdinalPosition)
	fwdb.SetIfNotNil(values, "java_type", r.JavaType)
	fwdb.SetIfNotNil(values, "java_field", r.JavaField)
	fwdb.SetIfNotNil(values, "dict_type", r.DictType)
	fwdb.SetIfNotNil(values, "example", r.Example)
	fwdb.SetIfNotNil(values, "create_operation", r.CreateOperation)
	fwdb.SetIfNotNil(values, "update_operation", r.UpdateOperation)
	fwdb.SetIfNotNil(values, "list_operation", r.ListOperation)
	fwdb.SetIfNotNil(values, "list_operation_condition", r.ListOperationCondition)
	fwdb.SetIfNotNil(values, "list_operation_result", r.ListOperationResult)
	fwdb.SetIfNotNil(values, "html_type", r.HTMLType)
	return values
}

type CodegenPreviewRespVO struct {
	FilePath string `json:"filePath"`
	Code     string `json:"code"`
}

func tableRespOf(row model.CodegenTable) CodegenTableRespVO {
	resp := CodegenTableRespVO{
		ID: web.Long(row.ID), Scene: row.Scene, TableName: row.TableName, TableComment: row.TableComment,
		Remark: row.Remark, ModuleName: row.ModuleName, BusinessName: row.BusinessName, ClassName: row.ClassName,
		ClassComment: row.ClassComment, Author: row.Author, TemplateType: row.TemplateType, FrontType: row.FrontType,
		ParentMenuID: longOf(row.ParentMenuID), MasterTableID: longOf(row.MasterTableID),
		SubJoinColumnID: longOf(row.SubJoinColumnID), TreeParentColumnID: longOf(row.TreeParentColumnID),
		TreeNameColumnID: longOf(row.TreeNameColumnID), DataSourceConfigID: row.DataSourceConfigID,
		CreateTime: web.Time(row.CreateTime), UpdateTime: web.Time(row.UpdateTime),
	}
	if row.SubJoinMany != nil {
		value := bool(*row.SubJoinMany)
		resp.SubJoinMany = &value
	}
	return resp
}

func columnRespOf(row model.CodegenColumn) CodegenColumnRespVO {
	return CodegenColumnRespVO{
		ID: web.Long(row.ID), TableID: web.Long(row.TableID), ColumnName: row.ColumnName, DataType: row.DataType,
		ColumnComment: row.ColumnComment, Nullable: bool(row.Nullable), PrimaryKey: bool(row.PrimaryKey),
		OrdinalPosition: row.OrdinalPosition, JavaType: row.JavaType, JavaField: row.JavaField, DictType: row.DictType,
		Example: row.Example, CreateOperation: bool(row.CreateOperation), UpdateOperation: bool(row.UpdateOperation),
		ListOperation: bool(row.ListOperation), ListOperationCondition: row.ListOperationCondition,
		ListOperationResult: bool(row.ListOperationResult), HTMLType: row.HTMLType, CreateTime: web.Time(row.CreateTime),
	}
}

func longOf(value *int64) *web.Long {
	if value == nil {
		return nil
	}
	long := web.Long(*value)
	return &long
}

// Handler 管理后台 - 代码生成器。
type Handler struct {
	service *Service
}

// NewHandler 构造代码生成 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/codegen/db/table/list", web.RequirePermission("infra:codegen:query"), h.databaseTableList,
		web.QueryParam("dataSourceConfigId", "integer", true),
		web.QueryParam("name", "string", false),
		web.QueryParam("comment", "string", false),
		web.Result[[]DatabaseTableRespVO]())
	routes.Handle(http.MethodGet, "/infra/codegen/table/list", web.RequirePermission("infra:codegen:query"), h.tableList, web.QueryParam("dataSourceConfigId", "integer", true), web.Result[[]CodegenTableRespVO]())
	routes.Handle(http.MethodGet, "/infra/codegen/table/page", web.RequirePermission("infra:codegen:query"), h.tablePage,
		web.PageParams(),
		web.QueryParam("tableName", "string", false),
		web.QueryParam("tableComment", "string", false),
		web.QueryParam("className", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[CodegenTableRespVO]]())
	routes.Handle(http.MethodGet, "/infra/codegen/detail", web.RequirePermission("infra:codegen:query"), h.detail, web.QueryParam("tableId", "integer", true), web.Result[CodegenDetailRespVO]())
	routes.Handle(http.MethodPost, "/infra/codegen/create-list", web.RequirePermission("infra:codegen:create"), h.createList, web.JSONBody[CodegenCreateListReqVO](), web.Result[[]web.Long]())
	routes.Handle(http.MethodPut, "/infra/codegen/update", web.RequirePermission("infra:codegen:update"), h.update, web.JSONBody[CodegenUpdateReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPut, "/infra/codegen/sync-from-db", web.RequirePermission("infra:codegen:update"), h.syncFromDB, web.QueryParam("tableId", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/codegen/delete", web.RequirePermission("infra:codegen:delete"), h.delete, web.QueryParam("tableId", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/codegen/delete-list", web.RequirePermission("infra:codegen:delete"), h.deleteList, web.QueryParam("tableIds", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/codegen/preview", web.RequirePermission("infra:codegen:preview"), h.preview, web.QueryParam("tableId", "integer", true), web.Result[[]CodegenPreviewRespVO]())
	routes.Handle(http.MethodGet, "/infra/codegen/download", web.RequirePermission("infra:codegen:download"), h.download, web.QueryParam("tableId", "integer", true), web.Download("application/zip"))
}

func (h *Handler) databaseTableList(c *gin.Context) {
	params := web.ParamsOf(c)
	dataSourceConfigID, err := params.RequiredLong("dataSourceConfigId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	name, comment := optionalString(params, "name"), optionalString(params, "comment")
	found, err := h.service.GetDatabaseTableList(c.Request.Context(), dataSourceConfigID, name, comment)
	resp := make([]DatabaseTableRespVO, 0, len(found))
	for _, table := range found {
		resp = append(resp, DatabaseTableRespVO{Name: table.Name, Comment: table.Comment})
	}
	web.Respond(c, resp, err)
}

func optionalString(params web.Params, name string) *string {
	if value, ok := params.String(name); ok {
		return &value
	}
	return nil
}

func (h *Handler) tableList(c *gin.Context) {
	dataSourceConfigID, err := web.ParamsOf(c).RequiredLong("dataSourceConfigId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetCodegenTableList(c.Request.Context(), dataSourceConfigID)
	resp := make([]CodegenTableRespVO, 0, len(rows))
	for _, row := range rows {
		resp = append(resp, tableRespOf(row))
	}
	web.Respond(c, resp, err)
}

func (h *Handler) tablePage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &CodegenTablePageReqVO{
		Page: b.Page(true), TableName: b.String("tableName"), TableComment: b.String("tableComment"),
		ClassName: b.String("className"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetCodegenTablePage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

func (h *Handler) detail(c *gin.Context) {
	tableID, err := web.ParamsOf(c).RequiredLong("tableId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	table, err := h.service.GetCodegenTable(ctx, tableID)
	if err != nil {
		web.Fail(c, err)
		return
	}
	// 表不存在时 table 为 null、columns 为空数组（BeanUtils.toBean(null) 为 null），不报错
	rows, err := h.service.GetCodegenColumnList(ctx, tableID)
	resp := CodegenDetailRespVO{Columns: make([]CodegenColumnRespVO, 0, len(rows))}
	if table != nil {
		tableResp := tableRespOf(*table)
		resp.Table = &tableResp
	}
	for _, row := range rows {
		resp.Columns = append(resp.Columns, columnRespOf(row))
	}
	web.Respond(c, resp, err)
}

func (h *Handler) createList(c *gin.Context) {
	req, err := web.Bind[CodegenCreateListReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	// SecurityFrameworkUtils#getLoginUserNickname：登录用户 info 里的 nickname，没有时为 null
	var author *string
	if user := web.LoginUser(c); user != nil {
		if nickname, ok := user.Info["nickname"]; ok {
			author = &nickname
		}
	}
	ids, err := h.service.CreateCodegenList(c.Request.Context(), web.Operator(c), author, req)
	resp := make([]web.Long, 0, len(ids))
	for _, id := range ids {
		resp = append(resp, web.Long(id))
	}
	web.Respond(c, resp, err)
}

// bindUpdate 解析 CodegenUpdateReqVO：先按 Jackson 读完整个请求体（嵌套对象逐层按同样的规则转换，类型错误带完整路径），
// 再按 @Valid 校验：table、columns 非 null，table 的各字段与 @AssertTrue，columns 每个成员的各字段（多个违规时 Java
// 不保证取哪一条，这里按 table、columns 的顺序取第一条）。
func bindUpdate(c *gin.Context) (*CodegenUpdateReqVO, error) {
	req := &CodegenUpdateReqVO{}
	if err := web.BindJSON(c, req); err != nil {
		return nil, err
	}
	if req.TableRaw != nil {
		req.Table = &CodegenTableSaveReqVO{}
		if err := web.DecodeNestedJSON(req.TableRaw, req.Table, "table"); err != nil {
			return nil, err
		}
	}
	if req.ColumnsRaw != nil {
		req.Columns = []*CodegenColumnSaveReqVO{}
		if err := web.DecodeNestedArray(req.ColumnsRaw, "columns", func(index int, item json.RawMessage) error {
			if item == nil {
				req.Columns = append(req.Columns, nil)
				return nil
			}
			column := &CodegenColumnSaveReqVO{}
			req.Columns = append(req.Columns, column)
			return web.DecodeNestedJSON(item, column, fmt.Sprintf("columns[%d]", index))
		}); err != nil {
			return nil, err
		}
	}
	if req.Table == nil {
		return nil, web.InvalidParam("表定义不能为空")
	}
	if req.Columns == nil {
		return nil, web.InvalidParam("字段定义不能为空")
	}
	if err := web.Validate(req.Table); err != nil {
		return nil, err
	}
	for _, column := range req.Columns {
		if column == nil {
			continue // @Valid 跳过 null 成员；service 里 BeanUtils.toBean（CollectionUtils.convertList）再滤掉
		}
		if err := web.Validate(column); err != nil {
			return nil, err
		}
	}
	return req, nil
}

func (h *Handler) update(c *gin.Context) {
	req, err := bindUpdate(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateCodegen(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) syncFromDB(c *gin.Context) {
	tableID, err := web.ParamsOf(c).RequiredLong("tableId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.SyncCodegenFromDB(c.Request.Context(), web.Operator(c), tableID))
}

func (h *Handler) delete(c *gin.Context) {
	tableID, err := web.ParamsOf(c).RequiredLong("tableId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteCodegen(c.Request.Context(), web.Operator(c), tableID))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.ParamsOf(c).RequiredLongList("tableIds")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteCodegenList(c.Request.Context(), web.Operator(c), ids))
}

func (h *Handler) preview(c *gin.Context) {
	tableID, err := web.ParamsOf(c).RequiredLong("tableId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	files, err := h.service.GenerationCodes(c.Request.Context(), tableID)
	web.Respond(c, web.MapList(files, func(file genFile) CodegenPreviewRespVO {
		return CodegenPreviewRespVO{FilePath: file.Path, Code: file.Code}
	}), err)
}

// download CodegenController#downloadCodegen：hutool ZipUtil.zip 按生成顺序写入各文件（DEFLATED，不写目录项），
// 经 FileTypeUtils#writeAttachment 以附件输出 codegen.zip。
func (h *Handler) download(c *gin.Context) {
	tableID, err := web.ParamsOf(c).RequiredLong("tableId")
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	files, err := h.service.GenerationCodes(c.Request.Context(), tableID)
	if err != nil {
		web.Fail(c, err)
		return
	}
	content, err := zipFiles(files, time.Now())
	if err != nil {
		web.Fail(c, err)
		return
	}
	header := c.Writer.Header()
	header.Set("X-Content-Type-Options", "nosniff")
	header.Set("Content-Disposition", `attachment;filename="codegen.zip";filename*=UTF-8''codegen.zip`)
	c.Data(http.StatusOK, "application/zip;charset=UTF-8", content) // 字符集同文件下载，由 server.servlet.encoding.force 补上
}

func zipFiles(files []genFile, modified time.Time) ([]byte, error) {
	var buf bytes.Buffer
	writer := zip.NewWriter(&buf)
	for _, file := range files {
		entry, err := writer.CreateHeader(&zip.FileHeader{Name: file.Path, Method: zip.Deflate, Modified: modified})
		if err != nil {
			return nil, err
		}
		if _, err := io.WriteString(entry, file.Code); err != nil {
			return nil, err
		}
	}
	if err := writer.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}
