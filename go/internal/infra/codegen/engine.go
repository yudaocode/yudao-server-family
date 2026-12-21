package codegen

import (
	"bytes"
	"embed"
	"errors"
	"fmt"
	"go/format"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"text/template"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// 代码生成引擎，对应 Java CodegenEngine（Velocity 模板）。模板用标准库 text/template 改写，经 embed 内嵌：
// Vue、TypeScript 与 SQL 模板用 `<% %>` 分隔符（避免与 Vue 的 `{{ }}` 冲突），Go 模板用默认的 `{{ }}`。
// Vue3 Element Plus（frontType 20）支持单表（ONE）、树表（TREE）、标准主子表及子表单独生成（SUB）；Java 配置
// 固定为 deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO（yudao-server 的
// application.yaml），模板按这组取值展开。后端生成 Go 代码代替 Java 代码；单表的 sql/sql.sql 与三个 Vue 文件与 Java
// 逐字节一致（testdata 对照 Java 实跑）。

//go:embed templates
var templateFS embed.FS

const (
	frontTypeVue3ElementPlus    = 20
	frontTypeVben2              = 30
	velocityLeft, velocityRight = "<%", "%>"
	goLeft, goRight             = "{{", "}}"
)

// errUnsupportedTemplate 首版不支持的前端类型或模板类型，按「功能未实现」返回。
var errUnsupportedTemplate = errors.New("代码生成不支持当前前端类型或表模板")

// genFile 生成的一个文件；按 Java 的生成顺序排列。
type genFile struct {
	Path string
	Code string
}

// genTemplate 一个模板与输出路径；vmPath 是 Java 对应的模板路径，prettyCode 按它判断（Go 文件为空，改用 gofmt）。
type genTemplate struct {
	name   string
	vmPath string
	path   func(*genContext) string
}

var serverTemplates = []genTemplate{
	{name: "go/model.go.tmpl", path: goFilePath("model.go")},
	{name: "go/service.go.tmpl", path: goFilePath("service.go")},
	{name: "go/handler.go.tmpl", path: goFilePath("handler.go")},
	{name: "go/errorcode.go.tmpl", path: goFilePath("errorcode.go")},
	{name: "sql/sql.sql.tmpl", vmPath: "codegen/sql/sql.vm", path: func(*genContext) string { return "sql/sql.sql" }},
}

var vue3Templates = []genTemplate{
	{name: "vue3/index.vue.tmpl", vmPath: "codegen/vue3/views/index.vue.vm", path: func(c *genContext) string {
		return c.vue3Root() + "views/" + c.Table.ModuleName + "/" + c.Table.BusinessName + "/index.vue"
	}},
	{name: "vue3/form.vue.tmpl", vmPath: "codegen/vue3/views/form.vue.vm", path: func(c *genContext) string {
		return c.vue3Root() + "views/" + c.Table.ModuleName + "/" + c.Table.BusinessName + "/" + c.SimpleClassName + "Form.vue"
	}},
	{name: "vue3/api.ts.tmpl", vmPath: "codegen/vue3/api/api.ts.vm", path: func(c *genContext) string {
		return c.vue3Root() + "api/" + c.Table.ModuleName + "/" + c.Table.BusinessName + "/index.ts"
	}},
}

// Vben2 与 Java 9be291b 的 vue3_vben 模板一致，文件名区分小写开头的 data 和大写开头的 Modal。
var vben2Templates = []genTemplate{
	{name: "vben2/data.ts.tmpl", vmPath: "codegen/vue3_vben/views/data.ts.vm", path: func(c *genContext) string { return c.vbenRoot("views") + c.ClassNameVar + ".data.ts" }},
	{name: "vben2/index.vue.tmpl", vmPath: "codegen/vue3_vben/views/index.vue.vm", path: func(c *genContext) string { return c.vbenRoot("views") + "index.vue" }},
	{name: "vben2/form.vue.tmpl", vmPath: "codegen/vue3_vben/views/form.vue.vm", path: func(c *genContext) string { return c.vbenRoot("views") + c.SimpleClassName + "Modal.vue" }},
	{name: "vben2/api.ts.tmpl", vmPath: "codegen/vue3_vben/api/api.ts.vm", path: func(c *genContext) string { return c.vbenRoot("api") + "index.ts" }},
}

func (c *genContext) vbenRoot(dir string) string {
	scene := "admin"
	if c.Table.Scene == enums.CodegenSceneApp {
		scene = "app"
	}
	return "yudao-ui-" + scene + "-vben/src/" + dir + "/" + c.Table.ModuleName + "/" + c.Table.BusinessName + "/"
}

func (c *genColumn) VbenDictType() string {
	switch c.JavaType {
	case "Integer", "Long", "Short", "Byte":
		return "number"
	case "Boolean":
		return "boolean"
	default:
		return "string"
	}
}

var subTemplate = genTemplate{name: "vue3/subForm.vue.tmpl", vmPath: "codegen/vue3/views/components/subForm.vue.vm", path: func(c *genContext) string {
	return c.Master.vue3Root() + "views/" + c.Master.Table.ModuleName + "/" + c.Master.Table.BusinessName + "/components/" + c.SimpleClassName + "Form.vue"
}}

// vue3Root CodegenEngine#vue3FilePath：`yudao-ui-${sceneEnum.basePackage}-vue3/src/`（admin 或 app）。
func (c *genContext) vue3Root() string {
	if c.Table.Scene == enums.CodegenSceneApp {
		return "yudao-ui-app-vue3/src/"
	}
	return "yudao-ui-admin-vue3/src/"
}

func goFilePath(name string) func(*genContext) string {
	return func(c *genContext) string {
		return "go/internal/" + c.Table.ModuleName + "/" + c.Table.BusinessName + "/" + name
	}
}

// templates 解析后的模板，按文件名索引；启动时解析，失败即 panic（模板随二进制内嵌，属于编程错误）。
var templates = mustParseTemplates()

func mustParseTemplates() map[string]*template.Template {
	parsed := map[string]*template.Template{}
	for _, item := range append(slices.Concat(serverTemplates, vue3Templates, vben2Templates), subTemplate) {
		source, err := templateFS.ReadFile("templates/" + item.name)
		if err != nil {
			panic(err)
		}
		left, right := velocityLeft, velocityRight
		if strings.HasPrefix(item.name, "go/") {
			left, right = goLeft, goRight
		}
		tmpl, err := template.New(item.name).Delims(left, right).Option("missingkey=error").
			Funcs(template.FuncMap{"quote": quoteGo, "comment": goComment}).
			Parse(gobbleDirectiveLines(string(source), left, right))
		if err != nil {
			panic(err)
		}
		parsed[item.name] = tmpl
	}
	return parsed
}

// gobbleDirectiveLines 模拟 Velocity 2 的 space gobbling（lines 模式）：一行里除首尾空白外只有控制动作（if、else、
// end、range、with、break、continue、注释、变量赋值）时，去掉这一行的首尾空白与换行，只留下动作本身。输出动作与
// 文字所在的行原样保留。
func gobbleDirectiveLines(source, left, right string) string {
	var out strings.Builder
	for _, line := range strings.SplitAfter(source, "\n") {
		if actions, ok := directiveOnly(line, left, right); ok {
			out.WriteString(actions)
			continue
		}
		out.WriteString(line)
	}
	return out.String()
}

func directiveOnly(line, left, right string) (string, bool) {
	body := strings.Trim(strings.TrimSuffix(strings.TrimSuffix(line, "\n"), "\r"), " \t")
	if body == "" {
		return "", false
	}
	var actions strings.Builder
	for body != "" {
		if !strings.HasPrefix(body, left) {
			return "", false
		}
		end := strings.Index(body[len(left):], right)
		if end < 0 {
			return "", false
		}
		action := body[:len(left)+end+len(right)]
		if !isControlAction(body[len(left) : len(left)+end]) {
			return "", false
		}
		actions.WriteString(action)
		body = strings.TrimLeft(body[len(action):], " \t")
	}
	return actions.String(), true
}

var assignAction = regexp.MustCompile(`^\$\w*\s*:?=`)

func isControlAction(inner string) bool {
	text := strings.TrimSpace(strings.TrimSuffix(strings.TrimPrefix(inner, "-"), "-"))
	switch {
	case text == "end", text == "else", text == "break", text == "continue":
		return true
	case strings.HasPrefix(text, "/*"), assignAction.MatchString(text):
		return true
	}
	for _, keyword := range []string{"if ", "else if ", "range ", "with ", "else with "} {
		if strings.HasPrefix(text, keyword) {
			return true
		}
	}
	return false
}

// genContext 模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量。
type genContext struct {
	HasMany                      bool
	Table                        genTable
	Columns                      []*genColumn
	PrimaryColumn                *genColumn
	TreeParent, TreeName         *genColumn
	Master                       *genContext
	Subs                         []*genContext
	Join                         *genColumn
	Many                         bool
	SubField, SubJSON, SubURL    string
	SimpleClassName              string
	SimpleClassNameUnderlineCase string
	ClassNameVar                 string
	SimpleClassNameStrikeCase    string
	PermissionPrefix             string
	BaseURL                      string
	DbType                       string
	// ParentMenuID 是 sql 里的 ${table.parentMenuId}：为 null 时 Velocity 原样输出引用文本。
	ParentMenuID string
	Functions    []genFunction
	Go           goContext
}

type genTable struct {
	TableName    string
	ModuleName   string
	BusinessName string
	ClassName    string
	ClassComment string
	Scene        int32
	TemplateType int32
}

type genFunction struct {
	Name  string
	Op    string
	Count int
}

// genColumn 字段与模板里由 CodegenHelper 计算的派生值。
type genColumn struct {
	ColumnName             string
	ColumnComment          string
	JavaType               string
	JavaField              string
	DictType               string
	HTMLType               string
	ListOperationCondition string
	PrimaryKey             bool
	Nullable               bool
	CreateOperation        bool
	UpdateOperation        bool
	ListOperation          bool
	ListOperationResult    bool

	IsCollection           bool
	IsLongCollection       bool
	IsCollectionFormColumn bool
	CollectionTsType       string
	DictMethod             string
	DictTypeUpper          string
	JavaTypeLower          string
	OptionalInTs           bool

	Go goColumn
}

func newGenColumn(column model.CodegenColumn) *genColumn {
	c := &genColumn{
		ColumnName: column.ColumnName, ColumnComment: column.ColumnComment, JavaType: column.JavaType,
		JavaField: column.JavaField, HTMLType: column.HTMLType, ListOperationCondition: column.ListOperationCondition,
		PrimaryKey: bool(column.PrimaryKey), Nullable: bool(column.Nullable), CreateOperation: bool(column.CreateOperation),
		UpdateOperation: bool(column.UpdateOperation), ListOperation: bool(column.ListOperation),
		ListOperationResult: bool(column.ListOperationResult),
	}
	if column.DictType != nil {
		c.DictType = *column.DictType
	}
	// CodegenHelper#isCollection、isLongCollection、getCollectionTsType
	c.IsCollection = c.HTMLType == "checkbox" && (c.JavaType == "String" || c.JavaType == "Integer" || c.JavaType == "Long")
	c.IsLongCollection = c.IsCollection && c.JavaType == "Long"
	c.IsCollectionFormColumn = c.IsCollection && (c.CreateOperation || c.UpdateOperation)
	switch {
	case c.JavaType == "String":
		c.CollectionTsType = "string[]"
	case c.IsLongCollection:
		c.CollectionTsType = "(number | string)[]"
	default:
		c.CollectionTsType = "number[]"
	}
	// 模板里计算 $dictMethod 的分支
	c.DictMethod = "getDictOptions"
	switch {
	case c.IsLongCollection:
		c.DictMethod = "getStrDictOptions"
	case c.JavaType == "Integer" || c.JavaType == "Long" || c.JavaType == "Byte" || c.JavaType == "Short":
		c.DictMethod = "getIntDictOptions"
	case c.JavaType == "String":
		c.DictMethod = "getStrDictOptions"
	case c.JavaType == "Boolean":
		c.DictMethod = "getBoolDictOptions"
	}
	c.DictTypeUpper = strings.ToUpper(c.DictType)
	c.JavaTypeLower = strings.ToLower(c.JavaType)
	c.OptionalInTs = c.UpdateOperation && !c.PrimaryKey && !c.Nullable
	c.Go = newGoColumn(c)
	return c
}

// usesAttrName Vue 模板对列表查询、列表展示与表单字段计算 `$javaField.substring(0,1)`，字段名为空串时 Java 抛
// StringIndexOutOfBoundsException（Velocity MethodInvocationException），整次生成失败。
func (c *genColumn) usesAttrName() bool {
	return c.ListOperation || c.ListOperationResult || c.CreateOperation || c.UpdateOperation
}

// newGenContext CodegenEngine#initBindingMap。
func newGenContext(dbType string, table model.CodegenTable, columns []model.CodegenColumn) (*genContext, error) {
	ctx := &genContext{
		Table: genTable{
			TableName: table.TableName, ModuleName: table.ModuleName, BusinessName: table.BusinessName,
			ClassName: table.ClassName, ClassComment: table.ClassComment, Scene: table.Scene, TemplateType: table.TemplateType,
		},
		DbType:       dbType,
		ParentMenuID: "${table.parentMenuId}",
	}
	if table.ParentMenuID != nil {
		ctx.ParentMenuID = strconv.FormatInt(*table.ParentMenuID, 10)
	}
	// Java 允许保存同名属性，生成的重复字段无法绑定。先保留所有用户命名，再按列序给重复项分配
	// 尚未使用的后缀，Go 的 JSON 标签、查询参数与前端都使用同一份结果，不改保存的元数据。
	names := make(map[string]int, len(columns))
	for _, column := range columns {
		names[column.JavaField] = 1
	}
	for _, column := range columns {
		base := column.JavaField
		if names[base] > 1 && base != "" {
			for names[column.JavaField] != 0 {
				column.JavaField = base + "_" + strconv.Itoa(names[base])
				names[base]++
			}
			names[column.JavaField] = 1
		} else {
			names[base]++
		}
		c := newGenColumn(column)
		if c.JavaField == "" && c.usesAttrName() {
			return nil, fmt.Errorf("字段 %s 的 Java 属性名为空，无法生成代码", column.ColumnName)
		}
		if table.TemplateType == enums.CodegenTemplateTypeTree {
			if table.TreeParentColumnID != nil && *table.TreeParentColumnID == column.ID {
				ctx.TreeParent = c
			}
			if table.TreeNameColumnID != nil && *table.TreeNameColumnID == column.ID {
				ctx.TreeName = c
			}
		}
		ctx.Columns = append(ctx.Columns, c)
		if ctx.PrimaryColumn == nil && c.PrimaryKey {
			ctx.PrimaryColumn = c
		}
	}
	if table.TemplateType == enums.CodegenTemplateTypeTree && (ctx.TreeParent == nil || ctx.TreeName == nil) {
		return nil, exception.InvalidParam(fmt.Sprintf("树表 %s 的父级列或名称列不存在", table.TableName))
	}
	// 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留）
	ctx.SimpleClassName = table.ClassName
	if !equalsIgnoreCase(table.ClassName, table.ModuleName) {
		ctx.SimpleClassName = removePrefix(table.ClassName, upperFirst(table.ModuleName))
	}
	ctx.ClassNameVar = lowerFirst(ctx.SimpleClassName)
	ctx.SimpleClassNameUnderlineCase = toUnderlineCase(ctx.SimpleClassName)
	ctx.SimpleClassNameStrikeCase = toSymbolCase(ctx.SimpleClassName, '-')
	ctx.PermissionPrefix = table.ModuleName + ":" + ctx.SimpleClassNameStrikeCase
	ctx.BaseURL = "/" + table.ModuleName + "/" + ctx.SimpleClassNameStrikeCase
	// sql.vm：importEnable=false 时没有「导入」按钮
	for index, name := range []string{"查询", "创建", "更新", "删除", "导出"} {
		ctx.Functions = append(ctx.Functions, genFunction{Name: name, Op: []string{"query", "create", "update", "delete", "export"}[index], Count: index + 1})
	}
	ctx.Go = newGoContext(ctx)
	if ctx.TreeParent != nil {
		// 树校验直接读取保存请求的两个字段，并沿 Long 主键查询父节点。
		if !slices.Contains(ctx.Go.SaveColumns, ctx.TreeParent) || ctx.TreeParent.Go.ReqType != "*int64" {
			return nil, exception.InvalidParam("树表父级列必须是可编辑的 Long 类型字段")
		}
		if !slices.Contains(ctx.Go.SaveColumns, ctx.TreeName) {
			return nil, exception.InvalidParam("树表名称列必须是可编辑字段")
		}
	}
	return ctx, nil
}

// supportsTemplate 当前可生成的前端与表组合。
func supportsTemplate(table model.CodegenTable) bool {
	if table.FrontType == frontTypeVben2 {
		return table.TemplateType == enums.CodegenTemplateTypeOne || table.TemplateType == enums.CodegenTemplateTypeSub
	}
	return table.FrontType == frontTypeVue3ElementPlus &&
		(table.TemplateType == enums.CodegenTemplateTypeOne || table.TemplateType == enums.CodegenTemplateTypeTree || table.TemplateType == enums.CodegenTemplateTypeMasterNormal || table.TemplateType == enums.CodegenTemplateTypeSub)
}

// execute CodegenEngine#execute：先后端（Go 代替 Java）与 sql/sql.sql，再前端。
func execute(dbType string, table model.CodegenTable, columns []model.CodegenColumn) ([]genFile, error) {
	return executeWithSubs(dbType, table, columns, nil, nil)
}

func executeWithSubs(dbType string, table model.CodegenTable, columns []model.CodegenColumn, subTables []model.CodegenTable, subColumns [][]model.CodegenColumn) ([]genFile, error) {
	if !supportsTemplate(table) {
		return nil, errUnsupportedTemplate
	}
	ctx, err := newGenContext(dbType, table, columns)
	if err != nil {
		return nil, err
	}
	if isMasterTemplate(table.TemplateType) && len(subTables) == 0 {
		return nil, exception.New(enums.CodegenMasterGenerationFailNoSub)
	}
	for i, sub := range subTables {
		child, err := newGenContext(dbType, sub, subColumns[i])
		if err != nil {
			return nil, err
		}
		for j, column := range subColumns[i] {
			if sub.SubJoinColumnID != nil && column.ID == *sub.SubJoinColumnID {
				child.Join = child.Columns[j]
				break
			}
		}
		if child.Join == nil {
			return nil, exception.New(enums.CodegenSubColumnNotExists, sub.ID)
		}
		if child.Join.Go.Base || (!child.Join.Go.Primary && child.Join.Go.ReqType != "*int64" && child.Join.Go.ReqType != "*int32") {
			return nil, exception.InvalidParam("子表关联列必须是整型业务字段")
		}
		child.Master, child.Many = ctx, sub.SubJoinMany != nil && bool(*sub.SubJoinMany)
		ctx.HasMany = ctx.HasMany || child.Many
		child.SubJSON = child.ClassNameVar
		child.SubURL = ctx.BaseURL + "/" + child.SimpleClassNameStrikeCase
		if child.Many {
			child.SubJSON += "s"
			child.SubURL += "/list-by-"
		} else {
			child.SubURL += "/get-by-"
		}
		child.SubURL += toSymbolCase(child.Join.JavaField, '-')
		child.SubField = goFieldName(child.SubJSON)
		ctx.Go.ModelJSON = ctx.Go.ModelJSON || child.Go.ModelJSON
		ctx.Subs = append(ctx.Subs, child)
	}
	var files []genFile
	seen := map[string]string{}
	render := func(item genTemplate, ctx *genContext) error {
		path := item.path(ctx)
		// CodegenEngine#registerGeneratedSource：路径重复时报错
		if previous, ok := seen[path]; ok {
			return fmt.Errorf("生成文件路径重复：%s，来源模板：%s、%s", path, previous, item.name)
		}
		seen[path] = item.name
		var buf bytes.Buffer
		if err := templates[item.name].Execute(&buf, ctx); err != nil {
			return err
		}
		code := buf.String()
		if item.vmPath == "" {
			formatted, err := format.Source(buf.Bytes())
			if err != nil {
				return fmt.Errorf("生成的 %s 不是合法的 Go 代码: %w", path, err)
			}
			code = string(formatted)
		} else {
			code = prettyCode(code, item.vmPath)
		}
		files = append(files, genFile{Path: path, Code: code})
		return nil
	}
	frontend := vue3Templates
	if table.FrontType == frontTypeVben2 {
		frontend = vben2Templates
	}
	for _, item := range slices.Concat(serverTemplates, frontend) {
		if err := render(item, ctx); err != nil {
			return nil, err
		}
	}
	for _, child := range ctx.Subs {
		if err := render(subTemplate, child); err != nil {
			return nil, err
		}
	}
	return files, nil
}

var (
	trailingCommaBrace       = regexp.MustCompile(`,\r?\n}`)
	trailingCommaIndentBrace = regexp.MustCompile(`,\r?\n  }`)
	blankLineSpaces          = regexp.MustCompile(`(?m)^[\t ]+$`)
)

// prettyCode CodegenEngine#prettyCode：去掉 Vue 里多余的逗号与未使用的导入。
func prettyCode(content, vmPath string) string {
	if !strings.Contains(vmPath, "vben5") && !strings.Contains(vmPath, "vue3_admin_uniapp") {
		content = trailingCommaBrace.ReplaceAllLiteralString(content, "\n}")
		content = trailingCommaIndentBrace.ReplaceAllLiteralString(content, "\n  }")
	}
	if countOf(content, "dateFormatter") == 1 {
		content = removeLineContains(content, "dateFormatter")
	}
	if countOf(content, "this.refs") >= 1 {
		content = strings.ReplaceAll(content, "this.refs", "this.$refs")
	}
	for _, name := range []string{"getIntDictOptions", "getStrDictOptions", "getBoolDictOptions"} {
		if countOf(content, name) == 1 {
			content = strings.ReplaceAll(content, name+", ", "")
		}
	}
	if countOf(content, "DICT_TYPE.") == 0 {
		content = removeLineContains(content, "DICT_TYPE")
	}
	if strings.Contains(vmPath, "vue3_admin_uniapp") {
		content = blankLineSpaces.ReplaceAllString(content, "")
		if !strings.HasSuffix(content, "\n") {
			content += "\n"
		}
	}
	return content
}
