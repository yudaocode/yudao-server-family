package codegen

import (
	"math/rand/v2"
	"strconv"
	"strings"

	fwdb "yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/infra/model"
)

// 表、字段定义的默认值，对应 Java CodegenBuilder。

// 模板类型 CodegenTemplateTypeEnum。
const (
	templateOne          = 1
	templateTree         = 2
	templateMasterNormal = 10
	templateMasterERP    = 11
	templateMasterInner  = 12
	templateSub          = 15
)

func isMasterTemplate(templateType int32) bool {
	return templateType == templateMasterNormal || templateType == templateMasterERP || templateType == templateMasterInner
}

// 生成场景 CodegenSceneEnum。
const (
	sceneAdmin = 1
	sceneApp   = 2
)

// baseDOFields CodegenBuilder.BASE_DO_FIELDS：BaseDO 与租户的字段。
var baseDOFields = map[string]bool{
	"createTime": true, "updateTime": true, "creator": true, "updater": true, "deleted": true, "tenantId": true,
}

// buildTable CodegenBuilder#buildTable + initTableDefault：以 system_dict_type 为例，模块 system、业务 dicttype、
// 类名 DictType；类描述去掉英文引号与末尾的「表」。
func buildTable(table *dbTableInfo) *model.CodegenTable {
	name := strings.ToLower(table.Name)
	after := subAfter(name, "_")
	return &model.CodegenTable{
		TableName:    table.Name,
		TableComment: table.Comment,
		ModuleName:   subBefore(name, "_"),
		BusinessName: strings.ToLower(toCamelCase(after)),
		ClassName:    upperFirst(toCamelCase(after)),
		ClassComment: removeSuffixIgnoreCase(sanitizeComment(table.Comment), "表"),
		TemplateType: templateOne,
	}
}

// buildColumns CodegenBuilder#buildColumns：排序从 1 开始，Byte 改为 Integer，dictType 从不推导（取列默认值 ”）。
func buildColumns(tableID int64, fields []dbField) []*model.CodegenColumn {
	columns := make([]*model.CodegenColumn, 0, len(fields))
	for i, field := range fields {
		javaType := field.JavaType
		if javaType == "Byte" {
			javaType = "Integer"
		}
		javaField := field.PropertyName
		primaryKey := field.KeyFlag
		inBase := baseDOFields[javaField]
		// CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；
		// LIST_RESULT_EXCLUDE = BASE − {createTime}
		inListExclude := javaField == "id" || (inBase && javaField != "createTime")
		condition := "="
		switch {
		case endsWithIgnoreCase(javaField, "name"):
			condition = "LIKE"
		case endsWithIgnoreCase(javaField, "time") || endsWithIgnoreCase(javaField, "date"):
			condition = "BETWEEN"
		}
		columns = append(columns, &model.CodegenColumn{
			TableID:                tableID,
			ColumnName:             field.Name,
			DataType:               field.JDBCType,
			ColumnComment:          sanitizeComment(field.Comment),
			Nullable:               fwdb.Bit(field.Nullable),
			PrimaryKey:             fwdb.Bit(primaryKey),
			OrdinalPosition:        int32(i + 1),
			JavaType:               javaType,
			JavaField:              javaField,
			Example:                example(javaField, field.Name),
			CreateOperation:        fwdb.Bit(!(javaField == "id" || inBase) && !primaryKey),
			UpdateOperation:        fwdb.Bit(!inBase || primaryKey),
			ListOperation:          fwdb.Bit(!inListExclude && !primaryKey),
			ListOperationCondition: condition,
			ListOperationResult:    fwdb.Bit(!(inBase && javaField != "createTime")),
			HTMLType:               htmlTypeOf(javaField, javaType),
		})
	}
	return columns
}

// htmlTypeMappings CodegenBuilder.COLUMN_HTML_TYPE_MAPPINGS：按属性名后缀（忽略大小写，后缀互不重叠）。
var htmlTypeMappings = [][2]string{
	{"status", "radio"}, {"sex", "radio"}, {"type", "select"}, {"image", "imageUpload"}, {"file", "fileUpload"},
	{"content", "editor"}, {"description", "editor"}, {"demo", "editor"}, {"time", "datetime"}, {"date", "datetime"},
}

// htmlTypeOf CodegenBuilder#processColumnUI：先按属性名后缀，Boolean 改为 radio，LocalDateTime 改为 datetime，兜底 input。
func htmlTypeOf(javaField, javaType string) string {
	switch javaType {
	case "Boolean":
		return "radio"
	case "LocalDateTime":
		return "datetime"
	}
	for _, mapping := range htmlTypeMappings {
		if endsWithIgnoreCase(javaField, mapping[0]) {
			return mapping[1]
		}
	}
	return "input"
}

// example CodegenBuilder#processColumnExample：按属性名、列名后缀给出随机示例值，都不满足时为 nil。
func example(javaField, columnName string) *string {
	endsWith := func(text string, suffixes ...string) bool {
		for _, suffix := range suffixes {
			if endsWithIgnoreCase(text, suffix) {
				return true
			}
		}
		return false
	}
	pick := func(values ...string) *string { return &values[rand.IntN(len(values))] }
	switch {
	case endsWith(javaField, "id", "price", "count"):
		// hutool randomInt(1, Short.MAX_VALUE)：[1, 32767)
		value := strconv.Itoa(1 + rand.IntN(32766))
		return &value
	case endsWith(javaField, "name"):
		return pick("张三", "李四", "王五", "赵六", "芋艿")
	case endsWith(javaField, "status", "type"):
		return pick("1", "2")
	case endsWith(columnName, "url"):
		return pick("https://www.iocoder.cn")
	case endsWith(columnName, "reason"):
		return pick("不喜欢", "不对", "不好", "不香")
	case endsWith(columnName, "description", "memo", "remark"):
		return pick("你猜", "随便", "你说的对")
	}
	return nil
}
