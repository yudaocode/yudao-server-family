package codegen

import (
	"fmt"
	"strconv"
	"strings"
	"unicode"

	"yudao-server-family/go/internal/infra/enums"
)

// 生成 Go 后端代码时每个字段的类型与转换，代替 Java 的 DO、VO、Mapper 模板。类型对应：
//
//	Long → int64；Integer、Short、Byte → int32；String 与其它未知类型 → string；Boolean → bool（库里 db.Bit）；
//	LocalDateTime、Date、LocalDate → time.Time（响应：LocalDate 为 [年,月,日] 的 web.LocalDate，其余为毫秒时间戳
//	web.Time；请求：LocalDate 为 web.LocalDate，另接受 [年,月,日]；分页查询：LocalDate 的 BETWEEN 为 LocalDate[]、其余条件为
//	LocalDate，见 goQuery）；BigDecimal、Double、Float →
//	json.Number（按数字原文读写）；多选字段（CodegenHelper#isCollection）→ db.JSONList（JSON 数组文本）。
//
// 主键一律按 Long（int64）生成，与 web.ID、web.IDs 一致。

type goColumn struct {
	// Field 导出字段名（goFieldName 映射、assignGoFields 去重）；JSON 名照原 javaField，库列照 columnName。
	Field string
	// GormTag model 的 gorm 标签里列名之后的部分：字段名恰为 gorm 按名识别的 CreatedAt、UpdatedAt 时关掉自动填时间
	// （gorm schema/field.go 对这两个名字的时间、整数字段默认 autoCreateTime、autoUpdateTime；Java 照写 null）。
	GormTag string
	// Base 是 BaseDO 与租户字段（createTime 等），model 里固定生成，不按字段单列。
	Base bool
	// Primary 是第一个主键字段，对应 model 的 ID。
	Primary bool
	// Kind long、int、string、bool、time、decimal；多选字段是元素的类型。
	Kind        string
	ModelType   string
	ReqType     string
	RespType    string
	ReqToModel  string
	ModelToResp string
	Validate    string
	UpdateStmt  string
	QueryType   string
	QueryBind   string
	Condition   string
}

// goContext Go 模板的包级信息。
type goContext struct {
	Package       string
	Struct        string
	PrimaryColumn string
	PKField       string
	PKJSON        string
	SaveColumns   []*genColumn
	RespColumns   []*genColumn
	PageColumns   []*genColumn
	ModelColumns  []*genColumn
	ErrNotExists  string
	AdminScene    bool
	ModelJSON     bool
	HandlerJSON   bool
	HandlerTime   bool
	HasBool       bool
	HasLongList   bool
	HasDict       bool
}

func goKind(javaType string) string {
	switch javaType {
	case "Long":
		return "long"
	case "Integer", "Short", "Byte":
		return "int"
	case "Boolean":
		return "bool"
	case "LocalDateTime", "Date", "LocalDate":
		return "time"
	case "BigDecimal", "Double", "Float":
		return "decimal"
	}
	return "string"
}

// goFieldName 导出字段名的映射（javaField 可以是任何合法的 Java 标识符，如 $price、_1，见 CodegenColumnSaveReqVO 只要求
// 非空）：id 为 ID；Go 标识符不接受的字符（Go 只认字母、_ 与十进制数字，Java 另认 $ 等货币符号、连接标点、组合记号、
// 字母数字等）按码点写成 U 加至少四位大写十六进制（$ 为 U0024）；再把首字符转大写，首字符不是大写字母（_、汉字等）时
// 加 X 前缀以保证导出；空串为 X。映射可能重名（_1 与 x_1 都是 X_1），由 assignGoFields 去重。
func goFieldName(javaField string) string {
	if javaField == "id" {
		return "ID"
	}
	var b strings.Builder
	for _, r := range javaField {
		if r == '_' || unicode.IsLetter(r) || unicode.IsDigit(r) {
			b.WriteRune(r)
		} else {
			fmt.Fprintf(&b, "U%04X", r)
		}
	}
	name := upperFirst(b.String())
	for _, r := range name {
		if !unicode.IsUpper(r) {
			return "X" + name
		}
		return name
	}
	return "X"
}

// goFixedModelFields model 里固定生成的字段（主键与 BaseDO、租户），普通列的字段名要避开。
var goFixedModelFields = map[string]bool{"ID": true, "TenantID": true, "Creator": true, "CreateTime": true, "Updater": true,
	"UpdateTime": true, "Deleted": true}

// assignGoFields 给每一列定下唯一的导出字段名，不略过任何列：先主键与 BaseDO 列、再普通列，各按列顺序取 goFieldName；
// 与已占用的名字（含 PageReqVO 的 Page，普通列另含 model 的固定字段）重名时依次加 _2、_3……（_1 与 x_1 为 X_1、X_1_2，
// 业务主键表里普通的 id 列为 ID_2）。字段名变了的列重新生成各处表达式。
func assignGoFields(columns []*genColumn, primary *genColumn) {
	used := map[string]bool{"Page": true}
	claim := func(c *genColumn, reserved map[string]bool) {
		base := goFieldName(c.JavaField)
		name := base
		for n := 2; used[name] || reserved[name]; n++ {
			name = base + "_" + strconv.Itoa(n)
		}
		used[name] = true
		if name != c.Go.Field {
			c.Go = newGoColumnNamed(c, name)
		}
	}
	for _, c := range columns {
		if c == primary || c.Go.Base {
			claim(c, nil)
		}
	}
	for _, c := range columns {
		if c != primary && !c.Go.Base {
			claim(c, goFixedModelFields)
		}
	}
}

func newGoColumn(c *genColumn) goColumn {
	return newGoColumnNamed(c, goFieldName(c.JavaField))
}

func newGoColumnNamed(c *genColumn, field string) goColumn {
	g := goColumn{Field: field, Base: baseDOFields[c.JavaField], Kind: goKind(c.JavaType)}
	switch field {
	case "CreatedAt":
		g.GormTag = ";autoCreateTime:false"
	case "UpdatedAt":
		g.GormTag = ";autoUpdateTime:false"
	}
	if c.IsCollection {
		elem := map[string]string{"string": "string", "int": "int32", "long": "int64"}[g.Kind]
		g.ModelType = "db.JSONList[" + elem + "]"
		g.ReqType = "[]" + elem
		g.RespType = "[]" + elem
		g.ReqToModel = "db.JSONList[" + elem + "](req." + g.Field + ")"
		g.UpdateStmt = "if req." + g.Field + " != nil {\n\t\tvalues[" + quoteGo(c.ColumnName) + "] = " + g.ReqToModel + "\n\t}"
		g.ModelToResp = "[]" + elem + "(row." + g.Field + ")"
		if g.Kind == "long" {
			g.RespType = "[]web.Long"
			g.ModelToResp = "longsOf(row." + g.Field + ")"
		}
	} else {
		base := map[string]string{"long": "int64", "int": "int32", "string": "string", "bool": "bool", "time": "time.Time",
			"decimal": "json.Number"}[g.Kind]
		g.ModelType, g.ReqType, g.RespType = "*"+base, "*"+base, "*"+base
		g.ReqToModel = "req." + g.Field
		g.ModelToResp = "row." + g.Field
		g.UpdateStmt = "db.SetIfNotNil(values, " + quoteGo(c.ColumnName) + ", req." + g.Field + ")"
		switch g.Kind {
		case "long":
			g.RespType, g.ModelToResp = "*web.Long", "web.LongPtr(row."+g.Field+")"
		case "bool":
			g.ModelType, g.ReqToModel, g.ModelToResp = "*db.Bit", "bitOf(req."+g.Field+")", "boolOf(row."+g.Field+")"
			g.UpdateStmt = "db.SetIfNotNil(values, " + quoteGo(c.ColumnName) + ", bitOf(req." + g.Field + "))"
		case "time":
			g.RespType, g.ModelToResp = "*web.Time", "web.TimePtr(row."+g.Field+")"
			if c.JavaType == "LocalDate" {
				// 请求也按 web.LocalDate 绑定：接受响应的 [年,月,日]，标量同 LocalDateTime 的入口
				g.ReqType, g.ReqToModel = "*web.LocalDate", "req."+g.Field+".TimePtr()"
				g.UpdateStmt = "db.SetIfNotNil(values, " + quoteGo(c.ColumnName) + ", " + g.ReqToModel + ")"
				g.RespType, g.ModelToResp = "*web.LocalDate", "web.LocalDatePtr(row."+g.Field+")"
			}
		}
	}
	// SaveReqVO：非空且非主键时，字符串与集合 @NotEmpty，其余 @NotNull
	if !c.Nullable && !c.PrimaryKey {
		rule := "required"
		if c.JavaType == "String" || c.IsCollection {
			rule = "notempty"
		}
		g.Validate = ` validate:"` + rule + `" msg:"` + rule + `=` + escapeTag(c.ColumnComment) + `不能为空"`
	}
	g.QueryType, g.QueryBind, g.Condition = goQuery(c, g)
	return g
}

// goQuery 分页查询条件（Java mapper.vm 的 listCondition 宏与 LambdaQueryWrapperX）。
func goQuery(c *genColumn, g goColumn) (queryType, bind, condition string) {
	name := quoteGo(c.JavaField)
	column := quoteGo(c.ColumnName)
	field := "req." + g.Field
	binders := map[string][2]string{"int": {"*int32", "Int"}, "long": {"*int64", "Long"}, "bool": {"*bool", "Bool"}}
	binder, ok := binders[g.Kind]
	if !ok || c.ListOperationCondition == "LIKE" {
		binder = [2]string{"*string", "String"}
	}
	queryType, bind = binder[0], "b."+binder[1]+"("+name+")"
	// pageReqVO.vm：DATE 列（LocalDate）的 BETWEEN 为带 @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") 的 LocalDate[]，
	// 其它条件（LIKE 除外）为不带注解的 LocalDate
	localDate := c.JavaType == "LocalDate" && !c.IsCollection && c.ListOperationCondition != "LIKE"
	// DATE 列的条件值按日期文本绑定（db.LocalDateValue，同 MyBatis 的 setObject(LocalDate)），不直接传 time.Time：
	// 零点落在夏令时间隙的那天，MySQL 按日期时间比较查不到、PostgreSQL 查成前一天（60afe45 复验）
	value := field
	if localDate && c.ListOperationCondition != "BETWEEN" {
		queryType, bind = "*time.Time", "b.LocalDate("+name+")"
		value = "db.LocalDateValue(" + field + ")"
	}
	switch {
	case c.IsCollection:
		condition = "q = db.JSONArrayContainsIfPresent(q, " + column + ", " + field + ", " +
			map[bool]string{true: "true", false: "false"}[c.ListOperationCondition == "!="] + ")"
	case c.ListOperationCondition == "BETWEEN" && g.Kind == "time":
		// 生成的字段带 @Schema 与 @DateTimeFormat：LocalDateTime[] 用 DateTimeRange（错误文案同生成的 VO），不用手写
		// 模块的 TimeRange
		queryType, bind = "web.TimeRange", "b.DateTimeRange("+name+")"
		between := "BetweenIfPresent"
		if localDate {
			bind, between = "b.LocalDateRange("+name+")", "BetweenLocalDateIfPresent"
		} else if c.JavaType == "Date" {
			// 自定义 javaType=Date：模板声明 Date[]，Spring 按 SimpleDateFormat 解析、没有 ISO 回退，错误的目标类型为
			// java.util.Date（60afe45 之前同 LocalDateTime[]）
			bind = "b.DateRange(" + name + ")"
		}
		condition = "q = db." + between + "(q, " + column + ", " + field + "[0], " + field + "[1])"
	case c.ListOperationCondition == "=" || c.ListOperationCondition == "BETWEEN":
		// 非时间字段的范围查询首版按相等处理
		condition = "q = db.EqIfPresent(q, " + column + ", " + value + ")"
	case c.ListOperationCondition == "!=":
		condition = "q = db.NeIfPresent(q, " + column + ", " + value + ")"
	case c.ListOperationCondition == ">" || c.ListOperationCondition == ">=" || c.ListOperationCondition == "<" ||
		c.ListOperationCondition == "<=":
		condition = "q = db.CompareIfPresent(q, " + column + ", " + quoteGo(c.ListOperationCondition) + ", " + value + ")"
	case c.ListOperationCondition == "LIKE" && g.Kind == "time":
		// 固定 Java 的 mapper 对 LocalDate、LocalDateTime 调 likeIfPresent(String) 编译不过，没有 Java 结果；Go 按文本
		// 绑定，对列显式格式化的文本包含匹配（DATE 为 yyyy-MM-dd，DATETIME 到微秒，不随 PostgreSQL 的 DateStyle 变化）
		like := "LikeDateTimeIfPresent"
		if c.JavaType == "LocalDate" {
			like = "LikeDateIfPresent"
		}
		condition = "q = db." + like + "(q, " + column + ", " + field + ")"
	case c.ListOperationCondition == "LIKE":
		condition = "q = db.LikeIfPresent(q, " + column + ", " + field + ")"
	}
	return queryType, bind, condition
}

// QueryDoc 查询条件在接口文档里的类型。
func (c *genColumn) QueryDoc() string {
	switch c.Go.QueryType {
	case "*int32", "*int64":
		return "integer"
	case "*bool":
		return "boolean"
	case "web.TimeRange":
		return "[]string"
	}
	return "string"
}

func newGoContext(ctx *genContext) goContext {
	g := goContext{Package: ctx.Table.BusinessName, Struct: goFieldName(ctx.SimpleClassName), AdminScene: ctx.Table.Scene != enums.CodegenSceneApp}
	g.ErrNotExists = g.Struct + "NotExists"
	// 没有标主键的字段时 model 的 ID 固定对应 id 列；有 id 列时按主键生成（同 MyBatis-Plus 默认的 id 主键），不再另起一个
	// 同列的字段（修订前按字段名重名略过，请求与详情里都没有这一列）
	primary := ctx.PrimaryColumn
	if primary == nil {
		for _, c := range ctx.Columns {
			if strings.EqualFold(c.ColumnName, "id") {
				primary = c
				break
			}
		}
	}
	assignGoFields(ctx.Columns, primary)
	g.PrimaryColumn, g.PKField, g.PKJSON = "id", "ID", "id"
	if primary != nil {
		primary.Go.Primary = true
		g.PrimaryColumn, g.PKField, g.PKJSON = primary.ColumnName, primary.Go.Field, primary.JavaField
	}
	for _, c := range ctx.Columns {
		if c.Go.Base || c == primary {
			if c.ListOperationResult {
				g.RespColumns = append(g.RespColumns, c)
			}
			if c.ListOperation {
				g.PageColumns = append(g.PageColumns, c)
			}
			continue
		}
		g.ModelColumns = append(g.ModelColumns, c)
		if c.CreateOperation || c.UpdateOperation {
			g.SaveColumns = append(g.SaveColumns, c)
		}
		if c.ListOperationResult {
			g.RespColumns = append(g.RespColumns, c)
		}
		if c.ListOperation {
			g.PageColumns = append(g.PageColumns, c)
		}
	}
	for _, c := range g.RespColumns {
		if c.DictType != "" {
			g.HasDict = true
			break
		}
	}
	for _, c := range g.ModelColumns {
		if c.Go.Kind == "decimal" && !c.IsCollection {
			g.ModelJSON = true
		}
		if c.Go.Kind == "bool" && !c.IsCollection {
			g.HasBool = true
		}
	}
	for _, c := range append(append([]*genColumn{}, g.SaveColumns...), g.RespColumns...) {
		if c.Go.Kind == "decimal" && !c.IsCollection && !c.Go.Base && c != primary {
			g.HandlerJSON = true
		}
		if c.IsLongCollection {
			g.HasLongList = true
		}
	}
	for _, c := range g.SaveColumns {
		if strings.HasPrefix(c.Go.ReqType, "*time.") {
			g.HandlerTime = true
		}
	}
	for _, c := range g.PageColumns {
		if strings.HasPrefix(c.Go.QueryType, "*time.") {
			g.HandlerTime = true
		}
	}
	return g
}

// baseResp BaseDO 字段在 RespVO 里的类型与取值（model 里固定为 Creator、CreateTime 等）。
func (c *genColumn) BaseRespType() string {
	switch c.JavaField {
	case "createTime", "updateTime":
		return "*web.Time"
	case "tenantId":
		return "web.Long"
	case "deleted":
		return "bool"
	}
	return "*string"
}

// BaseRespValue BaseDO 字段从 model 取值的表达式。
func (c *genColumn) BaseRespValue() string {
	switch c.JavaField {
	case "createTime":
		return "web.TimePtr(&row.CreateTime)"
	case "updateTime":
		return "web.TimePtr(&row.UpdateTime)"
	case "tenantId":
		return "web.Long(row.TenantID)"
	case "deleted":
		return "bool(row.Deleted)"
	case "creator":
		return "row.Creator"
	}
	return "row.Updater"
}

// ExcelValue 与 RespVO 共用字段名、类型和顺序。字典和集合按 Java 的转换器写入。
func (c *genColumn) ExcelValue() string {
	field := "row." + c.Go.Field
	if c.DictType != "" {
		converter := "DictCell"
		if c.IsCollection && !c.Go.Primary && !c.Go.Base {
			converter = "MultiDictCell"
		}
		return "excel." + converter + "(dicts, " + quoteGo(c.DictType) + ", " + field + ")"
	}
	var method string
	switch {
	case c.Go.Primary:
		method = "Long"
	case c.Go.Base:
		method = map[string]string{"web.Long": "Long", "bool": "Bool", "*web.Time": "DateTimeOf", "*string": "TextOf"}[c.BaseRespType()]
	case c.IsCollection:
		method = "JSONList"
	case c.JavaType == "LocalDate":
		method = "DateOf"
	default:
		method = map[string]string{"long": "LongOf", "int": "IntOf", "string": "TextOf", "bool": "BoolOf", "time": "DateTimeOf", "decimal": "DecimalOf"}[c.Go.Kind]
	}
	return "excel." + method + "(" + field + ")"
}

func (c *genColumn) ExcelFallible() bool {
	return c.DictType != "" || (!c.Go.Base && !c.Go.Primary && (c.IsCollection || c.Go.Kind == "decimal"))
}

// quoteGo Go 字符串字面量（strconv.Quote）。
func quoteGo(text string) string {
	return strconv.Quote(text)
}

// escapeTag 结构体标签里的文案：去掉会破坏标签语法的反引号、双引号、分号与换行。
func escapeTag(text string) string {
	return strings.NewReplacer("`", "'", `"`, "'", ";", "；", "\n", " ", "\r", " ", "\\", "/").Replace(text)
}

// comment 单行 Go 注释的文案：换行换成空格。
func goComment(text string) string {
	return strings.NewReplacer("\r\n", " ", "\n", " ", "\r", " ").Replace(text)
}

// Access 路由的访问规则：管理后台按权限码，用户 App 只要求登录（Java app 控制器不带 @PreAuthorize）。
func (c *genContext) Access(op string) string {
	if c.Go.AdminScene {
		return "web.RequirePermission(" + quoteGo(c.PermissionPrefix+":"+op) + ")"
	}
	return "web.Authenticated"
}
