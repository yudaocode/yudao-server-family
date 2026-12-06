// Package model 是 infra 模块共用的表结构，字段与仓库根 sql/ 的表一一对应，只映射用到的列。
//
// 约定与 system/model 相同：逻辑删除列 deleted 不映射，查询经 framework/db.NotDeleted，删除经 framework/db.MarkDeleted；
// 可空列与 Java 里可能为 null 的字段用指针，插入时 nil 不写，更新时只写调用方给出的列。
//
// 忽略租户的表（Java 标注 @TenantIgnore 的实体，查询不加租户条件）：
//   - infra_config：ConfigDO 标注 @TenantIgnore，表没有 tenant_id 列。
//   - infra_file_config、infra_file、infra_file_content：FileConfigDO、FileDO、FileContentDO 标注 @TenantIgnore，
//     三张表都没有 tenant_id 列，所有租户共用同一套文件配置与文件。
//   - infra_data_source_config：DataSourceConfigDO 标注 @TenantIgnore，表没有 tenant_id 列。
//   - infra_codegen_table、infra_codegen_column：CodegenTableDO、CodegenColumnDO 标注 @TenantIgnore，表没有 tenant_id 列。
//   - infra_job、infra_job_log：JobDO、JobLogDO 标注 @TenantIgnore，表没有 tenant_id 列。
//
// 按租户的表（实体继承 BaseDO、没有 @TenantIgnore，MyBatis 租户插件照常追加 tenant_id）：
//   - infra_api_access_log、infra_api_error_log。
package model

import (
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// 表名。
const (
	TableConfig       = "infra_config" // 无 tenant_id
	TableAPIAccessLog = "infra_api_access_log"
	TableAPIErrorLog  = "infra_api_error_log"
	TableFileConfig   = "infra_file_config"  // 无 tenant_id
	TableFile         = "infra_file"         // 无 tenant_id
	TableFileContent  = "infra_file_content" // 无 tenant_id
	// TableDataSourceConfig 无 tenant_id
	TableDataSourceConfig = "infra_data_source_config"
	TableCodegenTable     = "infra_codegen_table"  // 无 tenant_id
	TableCodegenColumn    = "infra_codegen_column" // 无 tenant_id
	TableJob              = "infra_job"            // 无 tenant_id
	TableJobLog           = "infra_job_log"        // 无 tenant_id
)

// Job infra_job，对应 Java JobDO（@TenantIgnore）。
type Job struct {
	ID             int64   `gorm:"column:id;primaryKey"`
	Name           string  `gorm:"column:name"`
	Status         int     `gorm:"column:status"`
	HandlerName    string  `gorm:"column:handler_name"`
	HandlerParam   *string `gorm:"column:handler_param"`
	CronExpression string  `gorm:"column:cron_expression"`
	RetryCount     int     `gorm:"column:retry_count"`
	RetryInterval  int     `gorm:"column:retry_interval"`
	MonitorTimeout int     `gorm:"column:monitor_timeout"`
	Audit
}

// JobLog infra_job_log，对应 Java JobLogDO（@TenantIgnore）。EndTime、Duration 在执行结束前为 NULL，Result 列默认空串。
type JobLog struct {
	ID           int64      `gorm:"column:id;primaryKey"`
	JobID        int64      `gorm:"column:job_id"`
	HandlerName  string     `gorm:"column:handler_name"`
	HandlerParam *string    `gorm:"column:handler_param"`
	ExecuteIndex int        `gorm:"column:execute_index"`
	BeginTime    time.Time  `gorm:"column:begin_time"`
	EndTime      *time.Time `gorm:"column:end_time"`
	Duration     *int       `gorm:"column:duration"`
	Status       int        `gorm:"column:status"`
	Result       *string    `gorm:"column:result"`
	Audit
}

// CodegenTable infra_codegen_table，对应 Java CodegenTableDO（@TenantIgnore）。作者 author 列 NOT NULL 且没有默认值，
// 登录用户没有昵称时 Author 为 nil、插入由数据库报错（与 Java 一致）。
type CodegenTable struct {
	ID                 int64   `gorm:"column:id;primaryKey"`
	DataSourceConfigID int64   `gorm:"column:data_source_config_id"`
	Scene              int32   `gorm:"column:scene"`
	TableName          string  `gorm:"column:table_name"`
	TableComment       string  `gorm:"column:table_comment"`
	Remark             *string `gorm:"column:remark"`
	ModuleName         string  `gorm:"column:module_name"`
	BusinessName       string  `gorm:"column:business_name"`
	ClassName          string  `gorm:"column:class_name"`
	ClassComment       string  `gorm:"column:class_comment"`
	Author             *string `gorm:"column:author"`
	TemplateType       int32   `gorm:"column:template_type"`
	FrontType          int32   `gorm:"column:front_type"`
	ParentMenuID       *int64  `gorm:"column:parent_menu_id"`
	MasterTableID      *int64  `gorm:"column:master_table_id"`
	SubJoinColumnID    *int64  `gorm:"column:sub_join_column_id"`
	SubJoinMany        *db.Bit `gorm:"column:sub_join_many"`
	TreeParentColumnID *int64  `gorm:"column:tree_parent_column_id"`
	TreeNameColumnID   *int64  `gorm:"column:tree_name_column_id"`
	Audit
}

// CodegenColumn infra_codegen_column，对应 Java CodegenColumnDO（@TenantIgnore）。DictType 为 nil 时取列默认值 ”，
// Example 可为 NULL。
type CodegenColumn struct {
	ID                     int64   `gorm:"column:id;primaryKey"`
	TableID                int64   `gorm:"column:table_id"`
	ColumnName             string  `gorm:"column:column_name"`
	DataType               string  `gorm:"column:data_type"`
	ColumnComment          string  `gorm:"column:column_comment"`
	Nullable               db.Bit  `gorm:"column:nullable"`
	PrimaryKey             db.Bit  `gorm:"column:primary_key"`
	OrdinalPosition        int32   `gorm:"column:ordinal_position"`
	JavaType               string  `gorm:"column:java_type"`
	JavaField              string  `gorm:"column:java_field"`
	DictType               *string `gorm:"column:dict_type"`
	Example                *string `gorm:"column:example"`
	CreateOperation        db.Bit  `gorm:"column:create_operation"`
	UpdateOperation        db.Bit  `gorm:"column:update_operation"`
	ListOperation          db.Bit  `gorm:"column:list_operation"`
	ListOperationCondition string  `gorm:"column:list_operation_condition"`
	ListOperationResult    db.Bit  `gorm:"column:list_operation_result"`
	HTMLType               string  `gorm:"column:html_type"`
	Audit
}

// DataSourceConfig infra_data_source_config，对应 Java DataSourceConfigDO（@TenantIgnore）。Password 是
// EncryptTypeHandler 加密后的密文（framework/db.Encryptor），可能为 NULL。
type DataSourceConfig struct {
	ID       int64   `gorm:"column:id;primaryKey"`
	Name     string  `gorm:"column:name"`
	URL      string  `gorm:"column:url"`
	Username string  `gorm:"column:username"`
	Password *string `gorm:"column:password"`
	Audit
}

// FileConfig infra_file_config，对应 Java FileConfigDO（@TenantIgnore）。Config 是带 `@class` 的 JSON 文本。
type FileConfig struct {
	ID      int64   `gorm:"column:id;primaryKey"`
	Name    string  `gorm:"column:name"`
	Storage int     `gorm:"column:storage"`
	Remark  *string `gorm:"column:remark"`
	Master  db.Bit  `gorm:"column:master"`
	Config  string  `gorm:"column:config"`
	Audit
}

// File infra_file，对应 Java FileDO（@TenantIgnore）。size 列是 int NOT NULL、没有默认值，Size 为 nil 时不写，
// 由数据库报错（与 Java 一致）。
type File struct {
	ID       int64   `gorm:"column:id;primaryKey"`
	ConfigID *int64  `gorm:"column:config_id"`
	Name     *string `gorm:"column:name"`
	Path     string  `gorm:"column:path"`
	URL      string  `gorm:"column:url"`
	Type     *string `gorm:"column:type"`
	Size     *int64  `gorm:"column:size"`
	Audit
}

// FileContent infra_file_content，对应 Java FileContentDO（@TenantIgnore），DB 存储器的文件内容。
type FileContent struct {
	ID       int64  `gorm:"column:id;primaryKey"`
	ConfigID int64  `gorm:"column:config_id"`
	Path     string `gorm:"column:path"`
	Content  []byte `gorm:"column:content"`
	Audit
}

// Audit 审计字段，对应 Java BaseDO（creator、create_time、updater、update_time）。
type Audit struct {
	Creator    *string   `gorm:"column:creator"`
	CreateTime time.Time `gorm:"column:create_time"`
	Updater    *string   `gorm:"column:updater"`
	UpdateTime time.Time `gorm:"column:update_time"`
}

// Config infra_config，对应 Java ConfigDO（@TenantIgnore）。
type Config struct {
	ID        int64   `gorm:"column:id;primaryKey"`
	Category  string  `gorm:"column:category"`
	Type      int     `gorm:"column:type"`
	Name      string  `gorm:"column:name"`
	ConfigKey string  `gorm:"column:config_key"`
	Value     string  `gorm:"column:value"`
	Visible   db.Bit  `gorm:"column:visible"`
	Remark    *string `gorm:"column:remark"`
	Audit
}

// APIAccessLog infra_api_access_log，对应 Java ApiAccessLogDO。
type APIAccessLog struct {
	ID              int64     `gorm:"column:id;primaryKey"`
	TraceID         string    `gorm:"column:trace_id"`
	UserID          int64     `gorm:"column:user_id"`
	UserType        int       `gorm:"column:user_type"`
	ApplicationName string    `gorm:"column:application_name"`
	RequestMethod   string    `gorm:"column:request_method"`
	RequestURL      string    `gorm:"column:request_url"`
	RequestParams   *string   `gorm:"column:request_params"`
	ResponseBody    *string   `gorm:"column:response_body"`
	UserIP          string    `gorm:"column:user_ip"`
	UserAgent       string    `gorm:"column:user_agent"`
	OperateModule   *string   `gorm:"column:operate_module"`
	OperateName     *string   `gorm:"column:operate_name"`
	OperateType     *int      `gorm:"column:operate_type"`
	BeginTime       time.Time `gorm:"column:begin_time"`
	EndTime         time.Time `gorm:"column:end_time"`
	Duration        int       `gorm:"column:duration"`
	ResultCode      int       `gorm:"column:result_code"`
	ResultMsg       *string   `gorm:"column:result_msg"`
	Audit
	TenantID int64 `gorm:"column:tenant_id"`
}

// APIErrorLog infra_api_error_log，对应 Java ApiErrorLogDO。
type APIErrorLog struct {
	ID                        int64      `gorm:"column:id;primaryKey"`
	TraceID                   string     `gorm:"column:trace_id"`
	UserID                    int64      `gorm:"column:user_id"`
	UserType                  int        `gorm:"column:user_type"`
	ApplicationName           string     `gorm:"column:application_name"`
	RequestMethod             string     `gorm:"column:request_method"`
	RequestURL                string     `gorm:"column:request_url"`
	RequestParams             string     `gorm:"column:request_params"`
	UserIP                    string     `gorm:"column:user_ip"`
	UserAgent                 string     `gorm:"column:user_agent"`
	ExceptionTime             time.Time  `gorm:"column:exception_time"`
	ExceptionName             string     `gorm:"column:exception_name"`
	ExceptionMessage          string     `gorm:"column:exception_message"`
	ExceptionRootCauseMessage string     `gorm:"column:exception_root_cause_message"`
	ExceptionStackTrace       string     `gorm:"column:exception_stack_trace"`
	ExceptionClassName        string     `gorm:"column:exception_class_name"`
	ExceptionFileName         string     `gorm:"column:exception_file_name"`
	ExceptionMethodName       string     `gorm:"column:exception_method_name"`
	ExceptionLineNumber       int        `gorm:"column:exception_line_number"`
	ProcessStatus             int        `gorm:"column:process_status"`
	ProcessTime               *time.Time `gorm:"column:process_time"`
	ProcessUserID             *int64     `gorm:"column:process_user_id"`
	Audit
	TenantID int64 `gorm:"column:tenant_id"`
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	common := []string{"creator", "create_time", "updater", "update_time", "deleted"}
	with := func(columns ...string) []string { return append(columns, common...) }
	return map[string][]string{
		TableConfig: with("id", "category", "type", "name", "config_key", "value", "visible", "remark"),
		TableAPIAccessLog: with("id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
			"request_params", "response_body", "user_ip", "user_agent", "operate_module", "operate_name", "operate_type",
			"begin_time", "end_time", "duration", "result_code", "result_msg", "tenant_id"),
		TableAPIErrorLog: with("id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
			"request_params", "user_ip", "user_agent", "exception_time", "exception_name", "exception_message",
			"exception_root_cause_message", "exception_stack_trace", "exception_class_name", "exception_file_name",
			"exception_method_name", "exception_line_number", "process_status", "process_time", "process_user_id", "tenant_id"),
		TableFileConfig:       with("id", "name", "storage", "remark", "master", "config"),
		TableFile:             with("id", "config_id", "name", "path", "url", "type", "size"),
		TableFileContent:      with("id", "config_id", "path", "content"),
		TableDataSourceConfig: with("id", "name", "url", "username", "password"),
		TableCodegenTable: with("id", "data_source_config_id", "scene", "table_name", "table_comment", "remark", "module_name",
			"business_name", "class_name", "class_comment", "author", "template_type", "front_type", "parent_menu_id",
			"master_table_id", "sub_join_column_id", "sub_join_many", "tree_parent_column_id", "tree_name_column_id"),
		TableCodegenColumn: with("id", "table_id", "column_name", "data_type", "column_comment", "nullable", "primary_key",
			"ordinal_position", "java_type", "java_field", "dict_type", "example", "create_operation", "update_operation",
			"list_operation", "list_operation_condition", "list_operation_result", "html_type"),
		TableJob: with("id", "name", "status", "handler_name", "handler_param", "cron_expression", "retry_count",
			"retry_interval", "monitor_timeout"),
		TableJobLog: with("id", "job_id", "handler_name", "handler_param", "execute_index", "begin_time", "end_time",
			"duration", "status", "result"),
	}
}
