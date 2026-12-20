// Package model 是 system 模块共用的表结构，字段与仓库根 sql/ 的表一一对应，只映射用到的列。
//
// 逻辑删除列 deleted 不映射：查询统一经 framework/db.NotDeleted，删除经 framework/db.MarkDeleted。
// 可空列与 Java 里可能为 null 的字段用指针：插入时 nil 不写（取列默认值），更新时只写调用方给出的列
// （framework/db.InsertRow、Updates，对应 MyBatis-Plus 默认的 NOT_NULL 字段策略）。
//
// 忽略租户的表（Java 标注 @TenantIgnore 的实体，查询不加租户条件）：
//   - system_tenant：TenantDO 标注 @TenantIgnore，表没有 tenant_id 列。
//   - system_tenant_package：TenantPackageDO 标注 @TenantIgnore。
//   - system_menu：MenuDO 标注 @TenantIgnore。
//   - system_dict_type、system_dict_data：DictTypeDO、DictDataDO 标注 @TenantIgnore。
//   - system_oauth2_client：OAuth2ClientDO 标注 @TenantIgnore。
//   - system_notify_template：NotifyTemplateDO 标注 @TenantIgnore。
//   - system_sms_channel、system_sms_template、system_sms_log、system_sms_code：短信的四个 DO 都标注 @TenantIgnore。
//
// system_post、system_user_post、system_user_role、system_role_menu、system_operate_log 继承 BaseDO 但没有
// @TenantIgnore，Java 的租户拦截器照样按 tenant_id 过滤（TenantDatabaseInterceptor#computeIgnoreTable），这里同样按租户隔离。
package model

import (
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// 表名。带 tenant_id 的表访问时必须经 framework/tenant 的作用域。
const (
	TableTenant             = "system_tenant"               // 无 tenant_id
	TableTenantPackage      = "system_tenant_package"       // 无 tenant_id
	TableUsers              = "system_users"                // 带 tenant_id，数据权限（dept_id、id）
	TableRole               = "system_role"                 // 带 tenant_id
	TableUserRole           = "system_user_role"            // 带 tenant_id
	TableRoleMenu           = "system_role_menu"            // 带 tenant_id
	TableMenu               = "system_menu"                 // 无 tenant_id
	TableDept               = "system_dept"                 // 带 tenant_id，数据权限（id）
	TablePost               = "system_post"                 // 带 tenant_id
	TableUserPost           = "system_user_post"            // 带 tenant_id
	TableDictType           = "system_dict_type"            // 无 tenant_id
	TableDictData           = "system_dict_data"            // 无 tenant_id
	TableOAuth2Client       = "system_oauth2_client"        // 无 tenant_id
	TableOAuth2AccessToken  = "system_oauth2_access_token"  // 带 tenant_id
	TableOAuth2Code         = "system_oauth2_code"          // 带 tenant_id
	TableOAuth2RefreshToken = "system_oauth2_refresh_token" // 带 tenant_id
	TableLoginLog           = "system_login_log"            // 带 tenant_id
	TableOperateLog         = "system_operate_log"          // 带 tenant_id
	TableNotice             = "system_notice"               // 带 tenant_id
	TableNotifyTemplate     = "system_notify_template"      // 无 tenant_id
	TableNotifyMessage      = "system_notify_message"       // 带 tenant_id
	TableSmsChannel         = "system_sms_channel"          // 无 tenant_id
	TableSmsTemplate        = "system_sms_template"         // 无 tenant_id
	TableSmsLog             = "system_sms_log"              // 无 tenant_id
	TableSmsCode            = "system_sms_code"             // 有 tenant_id 列，但 SmsCodeDO 标注 @TenantIgnore
	TableMailAccount        = "system_mail_account"         // 无 tenant_id
	TableMailTemplate       = "system_mail_template"        // 无 tenant_id
	TableMailLog            = "system_mail_log"             // 无 tenant_id
	TableSocialClient       = "system_social_client"        // 带 tenant_id
	TableSocialUser         = "system_social_user"          // 带 tenant_id
	TableSocialUserBind     = "system_social_user_bind"     // 带 tenant_id
)

// Audit 审计字段，对应 Java BaseDO（creator、create_time、updater、update_time）。
type Audit struct {
	Creator    *string   `gorm:"column:creator"`
	CreateTime time.Time `gorm:"column:create_time"`
	Updater    *string   `gorm:"column:updater"`
	UpdateTime time.Time `gorm:"column:update_time"`
}

// Tenant system_tenant，对应 Java TenantDO（@TenantIgnore）。
type Tenant struct {
	ID            int64         `gorm:"column:id;primaryKey"`
	Name          string        `gorm:"column:name"`
	ContactUserID *int64        `gorm:"column:contact_user_id"`
	ContactName   string        `gorm:"column:contact_name"`
	ContactMobile *string       `gorm:"column:contact_mobile"`
	Status        int           `gorm:"column:status"`
	Websites      db.StringList `gorm:"column:websites"`
	PackageID     int64         `gorm:"column:package_id"`
	ExpireTime    time.Time     `gorm:"column:expire_time"`
	AccountCount  int           `gorm:"column:account_count"`
	Audit
}

// PackageIDSystem TenantDO.PACKAGE_ID_SYSTEM：系统租户的套餐编号。
const PackageIDSystem = 0

// TenantPackage system_tenant_package，对应 Java TenantPackageDO（@TenantIgnore）。
type TenantPackage struct {
	ID      int64              `gorm:"column:id;primaryKey"`
	Name    string             `gorm:"column:name"`
	Status  int                `gorm:"column:status"`
	Remark  *string            `gorm:"column:remark"`
	MenuIDs db.NullableLongSet `gorm:"column:menu_ids"`
	Audit
}

// AdminUser system_users，对应 Java AdminUserDO。
type AdminUser struct {
	ID        int64      `gorm:"column:id;primaryKey"`
	Username  string     `gorm:"column:username"`
	Password  string     `gorm:"column:password"`
	Nickname  string     `gorm:"column:nickname"`
	Remark    *string    `gorm:"column:remark"`
	DeptID    *int64     `gorm:"column:dept_id"`
	PostIDs   db.LongSet `gorm:"column:post_ids"`
	Email     *string    `gorm:"column:email"`
	Mobile    *string    `gorm:"column:mobile"`
	Sex       *int       `gorm:"column:sex"`
	Avatar    *string    `gorm:"column:avatar"`
	Status    int        `gorm:"column:status"`
	LoginIP   *string    `gorm:"column:login_ip"`
	LoginDate *time.Time `gorm:"column:login_date"`
	TenantID  int64      `gorm:"column:tenant_id"`
	Audit
}

// Role system_role，对应 Java RoleDO。
type Role struct {
	ID               int64              `gorm:"column:id;primaryKey"`
	Name             string             `gorm:"column:name"`
	Code             string             `gorm:"column:code"`
	Sort             int                `gorm:"column:sort"`
	Status           int                `gorm:"column:status"`
	Type             int                `gorm:"column:type"`
	Remark           *string            `gorm:"column:remark"`
	DataScope        int                `gorm:"column:data_scope"`
	DataScopeDeptIDs db.NullableLongSet `gorm:"column:data_scope_dept_ids"`
	TenantID         int64              `gorm:"column:tenant_id"`
	Audit
}

// UserRole system_user_role，对应 Java UserRoleDO。
type UserRole struct {
	ID       int64 `gorm:"column:id;primaryKey"`
	UserID   int64 `gorm:"column:user_id"`
	RoleID   int64 `gorm:"column:role_id"`
	TenantID int64 `gorm:"column:tenant_id"`
	Audit
}

// RoleMenu system_role_menu，对应 Java RoleMenuDO。
type RoleMenu struct {
	ID       int64 `gorm:"column:id;primaryKey"`
	RoleID   int64 `gorm:"column:role_id"`
	MenuID   int64 `gorm:"column:menu_id"`
	TenantID int64 `gorm:"column:tenant_id"`
	Audit
}

// Menu system_menu，对应 Java MenuDO（@TenantIgnore）。
type Menu struct {
	ID            int64   `gorm:"column:id;primaryKey"`
	Name          string  `gorm:"column:name"`
	Permission    string  `gorm:"column:permission"`
	Type          int     `gorm:"column:type"`
	Sort          int     `gorm:"column:sort"`
	ParentID      int64   `gorm:"column:parent_id"`
	Path          *string `gorm:"column:path"`
	Icon          *string `gorm:"column:icon"`
	Component     *string `gorm:"column:component"`
	ComponentName *string `gorm:"column:component_name"`
	Status        int     `gorm:"column:status"`
	Visible       db.Bit  `gorm:"column:visible"`
	KeepAlive     db.Bit  `gorm:"column:keep_alive"`
	AlwaysShow    db.Bit  `gorm:"column:always_show"`
	Audit
}

// Dept system_dept，对应 Java DeptDO。
type Dept struct {
	ID           int64   `gorm:"column:id;primaryKey"`
	Name         string  `gorm:"column:name"`
	ParentID     int64   `gorm:"column:parent_id"`
	Sort         int     `gorm:"column:sort"`
	LeaderUserID *int64  `gorm:"column:leader_user_id"`
	Phone        *string `gorm:"column:phone"`
	Email        *string `gorm:"column:email"`
	Status       int     `gorm:"column:status"`
	TenantID     int64   `gorm:"column:tenant_id"`
	Audit
}

// DeptParentIDRoot DeptDO.PARENT_ID_ROOT。
const DeptParentIDRoot = 0

// Post system_post，对应 Java PostDO。
type Post struct {
	ID       int64   `gorm:"column:id;primaryKey"`
	Code     string  `gorm:"column:code"`
	Name     string  `gorm:"column:name"`
	Sort     int     `gorm:"column:sort"`
	Status   int     `gorm:"column:status"`
	Remark   *string `gorm:"column:remark"`
	TenantID int64   `gorm:"column:tenant_id"`
	Audit
}

// UserPost system_user_post，对应 Java UserPostDO。
type UserPost struct {
	ID       int64 `gorm:"column:id;primaryKey"`
	UserID   int64 `gorm:"column:user_id"`
	PostID   int64 `gorm:"column:post_id"`
	TenantID int64 `gorm:"column:tenant_id"`
	Audit
}

// DictType system_dict_type，对应 Java DictTypeDO（@TenantIgnore）。
type DictType struct {
	ID          int64      `gorm:"column:id;primaryKey"`
	Name        string     `gorm:"column:name"`
	Type        string     `gorm:"column:type"`
	Status      int        `gorm:"column:status"`
	Remark      *string    `gorm:"column:remark"`
	DeletedTime *time.Time `gorm:"column:deleted_time"`
	Audit
}

// DictData system_dict_data，对应 Java DictDataDO（@TenantIgnore）。
type DictData struct {
	ID        int64   `gorm:"column:id;primaryKey"`
	Sort      int     `gorm:"column:sort"`
	Label     string  `gorm:"column:label"`
	Value     string  `gorm:"column:value"`
	DictType  string  `gorm:"column:dict_type"`
	Status    int     `gorm:"column:status"`
	ColorType *string `gorm:"column:color_type"`
	CSSClass  *string `gorm:"column:css_class"`
	Remark    *string `gorm:"column:remark"`
	Audit
}

// OAuth2Client system_oauth2_client，对应 Java OAuth2ClientDO（无租户）。列表列是 JacksonTypeHandler 写的 JSON 数组，
// 原样保存文本，读取时按 notify.DecodeParams 解析。含密钥，不要写进日志。
type OAuth2Client struct {
	ID                          int64   `gorm:"column:id;primaryKey"`
	ClientID                    string  `gorm:"column:client_id"`
	Secret                      string  `gorm:"column:secret"`
	Name                        string  `gorm:"column:name"`
	Logo                        string  `gorm:"column:logo"`
	Description                 *string `gorm:"column:description"`
	Status                      int     `gorm:"column:status"`
	AccessTokenValiditySeconds  int     `gorm:"column:access_token_validity_seconds"`
	RefreshTokenValiditySeconds int     `gorm:"column:refresh_token_validity_seconds"`
	RedirectURIs                *string `gorm:"column:redirect_uris"`
	AuthorizedGrantTypes        *string `gorm:"column:authorized_grant_types"`
	Scopes                      *string `gorm:"column:scopes"`
	AutoApproveScopes           *string `gorm:"column:auto_approve_scopes"`
	Authorities                 *string `gorm:"column:authorities"`
	ResourceIDs                 *string `gorm:"column:resource_ids"`
	AdditionalInformation       *string `gorm:"column:additional_information"`
	Audit
}

// OAuth2AccessToken system_oauth2_access_token，对应 Java OAuth2AccessTokenDO。
type OAuth2AccessToken struct {
	ID           int64     `gorm:"column:id;primaryKey"`
	UserID       int64     `gorm:"column:user_id"`
	UserType     int       `gorm:"column:user_type"`
	UserInfo     string    `gorm:"column:user_info"`
	AccessToken  string    `gorm:"column:access_token"`
	RefreshToken string    `gorm:"column:refresh_token"`
	ClientID     string    `gorm:"column:client_id"`
	Scopes       *string   `gorm:"column:scopes"`
	ExpiresTime  time.Time `gorm:"column:expires_time"`
	Creator      *string   `gorm:"column:creator"`
	CreateTime   time.Time `gorm:"column:create_time"`
	Updater      *string   `gorm:"column:updater"`
	UpdateTime   time.Time `gorm:"column:update_time"`
	TenantID     int64     `gorm:"column:tenant_id"`
}

// OAuth2RefreshToken system_oauth2_refresh_token，对应 Java OAuth2RefreshTokenDO。
type OAuth2RefreshToken struct {
	ID           int64     `gorm:"column:id;primaryKey"`
	UserID       int64     `gorm:"column:user_id"`
	RefreshToken string    `gorm:"column:refresh_token"`
	UserType     int       `gorm:"column:user_type"`
	ClientID     string    `gorm:"column:client_id"`
	Scopes       *string   `gorm:"column:scopes"`
	ExpiresTime  time.Time `gorm:"column:expires_time"`
	Creator      *string   `gorm:"column:creator"`
	CreateTime   time.Time `gorm:"column:create_time"`
	Updater      *string   `gorm:"column:updater"`
	UpdateTime   time.Time `gorm:"column:update_time"`
	TenantID     int64     `gorm:"column:tenant_id"`
}

// LoginLog system_login_log，对应 Java LoginLogDO。
type LoginLog struct {
	ID         int64     `gorm:"column:id;primaryKey"`
	LogType    int64     `gorm:"column:log_type"`
	TraceID    string    `gorm:"column:trace_id"`
	UserID     int64     `gorm:"column:user_id"`
	UserType   int       `gorm:"column:user_type"`
	Username   string    `gorm:"column:username"`
	Result     int       `gorm:"column:result"`
	UserIP     string    `gorm:"column:user_ip"`
	UserAgent  string    `gorm:"column:user_agent"`
	Creator    *string   `gorm:"column:creator"`
	CreateTime time.Time `gorm:"column:create_time"`
	Updater    *string   `gorm:"column:updater"`
	UpdateTime time.Time `gorm:"column:update_time"`
	TenantID   int64     `gorm:"column:tenant_id"`
}

// OperateLog system_operate_log，对应 Java OperateLogDO。
type OperateLog struct {
	ID            int64   `gorm:"column:id;primaryKey"`
	TraceID       string  `gorm:"column:trace_id"`
	UserID        int64   `gorm:"column:user_id"`
	UserType      int     `gorm:"column:user_type"`
	Type          string  `gorm:"column:type"`
	SubType       string  `gorm:"column:sub_type"`
	BizID         int64   `gorm:"column:biz_id"`
	Action        string  `gorm:"column:action"`
	Extra         string  `gorm:"column:extra"`
	RequestMethod *string `gorm:"column:request_method"`
	RequestURL    *string `gorm:"column:request_url"`
	UserIP        *string `gorm:"column:user_ip"`
	UserAgent     *string `gorm:"column:user_agent"`
	TenantID      int64   `gorm:"column:tenant_id"`
	Audit
}

// Notice system_notice，对应 Java NoticeDO。
type Notice struct {
	ID       int64   `gorm:"column:id;primaryKey"`
	Title    string  `gorm:"column:title"`
	Type     int     `gorm:"column:type"`
	Content  *string `gorm:"column:content"`
	Status   *int    `gorm:"column:status"`
	TenantID int64   `gorm:"column:tenant_id"`
	Audit
}

// NotifyTemplate system_notify_template，对应 Java NotifyTemplateDO（@TenantIgnore）。Params 是 JacksonTypeHandler 的
// JSON 文本（`List<String>`），由 notify 包读写。
type NotifyTemplate struct {
	ID       int64   `gorm:"column:id;primaryKey"`
	Name     string  `gorm:"column:name"`
	Code     string  `gorm:"column:code"`
	Type     int     `gorm:"column:type"`
	Nickname string  `gorm:"column:nickname"`
	Content  string  `gorm:"column:content"`
	Params   *string `gorm:"column:params"`
	Status   int     `gorm:"column:status"`
	Remark   *string `gorm:"column:remark"`
	Audit
}

// NotifyMessage system_notify_message，对应 Java NotifyMessageDO。TemplateParams 是 JacksonTypeHandler 的 JSON 文本
// （`Map<String, Object>`），由 notify 包读写。
type NotifyMessage struct {
	ID               int64      `gorm:"column:id;primaryKey"`
	UserID           int64      `gorm:"column:user_id"`
	UserType         int        `gorm:"column:user_type"`
	TemplateID       int64      `gorm:"column:template_id"`
	TemplateCode     string     `gorm:"column:template_code"`
	TemplateType     int        `gorm:"column:template_type"`
	TemplateNickname string     `gorm:"column:template_nickname"`
	TemplateContent  string     `gorm:"column:template_content"`
	TemplateParams   *string    `gorm:"column:template_params"`
	ReadStatus       db.Bit     `gorm:"column:read_status"`
	ReadTime         *time.Time `gorm:"column:read_time"`
	TenantID         int64      `gorm:"column:tenant_id"`
	Audit
}

// SmsChannel system_sms_channel，对应 Java SmsChannelDO（@TenantIgnore）。
type SmsChannel struct {
	ID          int64   `gorm:"column:id;primaryKey"`
	Signature   string  `gorm:"column:signature"`
	Code        string  `gorm:"column:code"`
	Status      int     `gorm:"column:status"`
	Remark      *string `gorm:"column:remark"`
	APIKey      string  `gorm:"column:api_key"`
	APISecret   *string `gorm:"column:api_secret"`
	CallbackURL *string `gorm:"column:callback_url"`
	Audit
}

// SmsTemplate system_sms_template，对应 Java SmsTemplateDO（@TenantIgnore）。Params 是 JacksonTypeHandler 的 JSON
// 文本（`List<String>`），由 sms 包读写。
type SmsTemplate struct {
	ID            int64   `gorm:"column:id;primaryKey"`
	Type          int     `gorm:"column:type"`
	Status        int     `gorm:"column:status"`
	Code          string  `gorm:"column:code"`
	Name          string  `gorm:"column:name"`
	Content       string  `gorm:"column:content"`
	Params        *string `gorm:"column:params"`
	Remark        *string `gorm:"column:remark"`
	APITemplateID string  `gorm:"column:api_template_id"`
	ChannelID     int64   `gorm:"column:channel_id"`
	ChannelCode   string  `gorm:"column:channel_code"`
	Audit
}

// SmsLog system_sms_log，对应 Java SmsLogDO（@TenantIgnore）。TemplateParams 是 JacksonTypeHandler 的 JSON 文本
// （`Map<String, Object>`）。
type SmsLog struct {
	ID              int64      `gorm:"column:id;primaryKey"`
	ChannelID       int64      `gorm:"column:channel_id"`
	ChannelCode     string     `gorm:"column:channel_code"`
	TemplateID      int64      `gorm:"column:template_id"`
	TemplateCode    string     `gorm:"column:template_code"`
	TemplateType    int        `gorm:"column:template_type"`
	TemplateContent string     `gorm:"column:template_content"`
	TemplateParams  *string    `gorm:"column:template_params"`
	APITemplateID   string     `gorm:"column:api_template_id"`
	Mobile          string     `gorm:"column:mobile"`
	UserID          *int64     `gorm:"column:user_id"`
	UserType        *int       `gorm:"column:user_type"`
	SendStatus      int        `gorm:"column:send_status"`
	SendTime        *time.Time `gorm:"column:send_time"`
	APISendCode     *string    `gorm:"column:api_send_code"`
	APISendMsg      *string    `gorm:"column:api_send_msg"`
	APIRequestID    *string    `gorm:"column:api_request_id"`
	APISerialNo     *string    `gorm:"column:api_serial_no"`
	ReceiveStatus   int        `gorm:"column:receive_status"`
	ReceiveTime     *time.Time `gorm:"column:receive_time"`
	APIReceiveCode  *string    `gorm:"column:api_receive_code"`
	APIReceiveMsg   *string    `gorm:"column:api_receive_msg"`
	Audit
}

// SmsCode system_sms_code，对应 Java SmsCodeDO（@TenantIgnore，表里的 tenant_id 不写、取默认值 0）。
type SmsCode struct {
	ID         int64      `gorm:"column:id;primaryKey"`
	Mobile     string     `gorm:"column:mobile"`
	Code       string     `gorm:"column:code"`
	Scene      int        `gorm:"column:scene"`
	CreateIP   string     `gorm:"column:create_ip"`
	TodayIndex int        `gorm:"column:today_index"`
	Used       int        `gorm:"column:used"` // IntegerBooleanTypeHandler：1 为已使用
	UsedTime   *time.Time `gorm:"column:used_time"`
	UsedIP     *string    `gorm:"column:used_ip"`
	// TenantID 签发时的租户（Java @TenantIgnore 不写此列，恒为 0）。Go 写入请求租户，使用时须一致。
	TenantID int64 `gorm:"column:tenant_id"`
	Audit
}

// MailAccount system_mail_account，对应 Java MailAccountDO（@TenantIgnore）。密码明文存储（没有加密类型处理器）。
type MailAccount struct {
	ID             int64  `gorm:"column:id;primaryKey"`
	Mail           string `gorm:"column:mail"`
	Username       string `gorm:"column:username"`
	Password       string `gorm:"column:password"`
	Host           string `gorm:"column:host"`
	Port           int    `gorm:"column:port"`
	SslEnable      db.Bit `gorm:"column:ssl_enable"`
	StarttlsEnable db.Bit `gorm:"column:starttls_enable"`
	Timeout        int    `gorm:"column:timeout"`
	Audit
}

// MailTemplate system_mail_template，对应 Java MailTemplateDO（@TenantIgnore）。Params 是 JacksonTypeHandler 的 JSON
// 文本（`List<String>`）。
type MailTemplate struct {
	ID        int64   `gorm:"column:id;primaryKey"`
	Name      string  `gorm:"column:name"`
	Code      string  `gorm:"column:code"`
	AccountID int64   `gorm:"column:account_id"`
	Nickname  *string `gorm:"column:nickname"`
	Title     string  `gorm:"column:title"`
	Content   string  `gorm:"column:content"`
	Params    *string `gorm:"column:params"`
	Status    int     `gorm:"column:status"`
	Remark    *string `gorm:"column:remark"`
	Audit
}

// MailLog system_mail_log，对应 Java MailLogDO（@TenantIgnore）。三个收件人列是 StringListTypeHandler 的逗号连接文本，
// TemplateParams 是 JacksonTypeHandler 的 JSON 文本（`Map<String, Object>`）。
type MailLog struct {
	ID               int64      `gorm:"column:id;primaryKey"`
	UserID           *int64     `gorm:"column:user_id"`
	UserType         *int       `gorm:"column:user_type"`
	ToMails          *string    `gorm:"column:to_mails"`
	CcMails          *string    `gorm:"column:cc_mails"`
	BccMails         *string    `gorm:"column:bcc_mails"`
	AccountID        int64      `gorm:"column:account_id"`
	FromMail         string     `gorm:"column:from_mail"`
	TemplateID       int64      `gorm:"column:template_id"`
	TemplateCode     string     `gorm:"column:template_code"`
	TemplateNickname *string    `gorm:"column:template_nickname"`
	TemplateTitle    string     `gorm:"column:template_title"`
	TemplateContent  string     `gorm:"column:template_content"`
	TemplateParams   *string    `gorm:"column:template_params"`
	SendStatus       int        `gorm:"column:send_status"`
	SendTime         *time.Time `gorm:"column:send_time"`
	SendMessageID    *string    `gorm:"column:send_message_id"`
	SendException    *string    `gorm:"column:send_exception"`
	Audit
}

// SocialClient system_social_client，对应 Java SocialClientDO（按租户隔离）。含密钥，不要写进日志。
type SocialClient struct {
	ID           int64   `gorm:"column:id;primaryKey"`
	Name         string  `gorm:"column:name"`
	SocialType   int     `gorm:"column:social_type"`
	UserType     int     `gorm:"column:user_type"`
	ClientID     string  `gorm:"column:client_id"`
	ClientSecret string  `gorm:"column:client_secret"`
	AgentID      *string `gorm:"column:agent_id"`
	PublicKey    *string `gorm:"column:public_key"`
	Status       int     `gorm:"column:status"`
	TenantID     int64   `gorm:"column:tenant_id"`
	Audit
}

// SocialUser system_social_user，对应 Java SocialUserDO（按租户隔离）。Go 不写 token、state，code 写空串（见 social 包）。
type SocialUser struct {
	ID           int64   `gorm:"column:id;primaryKey"`
	Type         int     `gorm:"column:type"`
	Openid       string  `gorm:"column:openid"`
	Token        *string `gorm:"column:token"`
	RawTokenInfo string  `gorm:"column:raw_token_info"`
	Nickname     string  `gorm:"column:nickname"`
	Avatar       *string `gorm:"column:avatar"`
	RawUserInfo  string  `gorm:"column:raw_user_info"`
	Code         string  `gorm:"column:code"`
	State        *string `gorm:"column:state"`
	TenantID     int64   `gorm:"column:tenant_id"`
	Audit
}

// SocialUserBind system_social_user_bind，对应 Java SocialUserBindDO（按租户隔离）。
type SocialUserBind struct {
	ID           int64 `gorm:"column:id;primaryKey"`
	UserID       int64 `gorm:"column:user_id"`
	UserType     int   `gorm:"column:user_type"`
	SocialType   int   `gorm:"column:social_type"`
	SocialUserID int64 `gorm:"column:social_user_id"`
	TenantID     int64 `gorm:"column:tenant_id"`
	Audit
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	common := []string{"creator", "create_time", "updater", "update_time", "deleted"}
	with := func(columns ...string) []string { return append(columns, common...) }
	return map[string][]string{
		TableTenant:             with("id", "name", "contact_user_id", "contact_name", "contact_mobile", "status", "websites", "package_id", "expire_time", "account_count"),
		TableTenantPackage:      with("id", "name", "status", "remark", "menu_ids"),
		TableUsers:              with("id", "username", "password", "nickname", "remark", "dept_id", "post_ids", "email", "mobile", "sex", "avatar", "status", "login_ip", "login_date", "tenant_id"),
		TableRole:               with("id", "name", "code", "sort", "status", "type", "remark", "data_scope", "data_scope_dept_ids", "tenant_id"),
		TableUserRole:           with("id", "user_id", "role_id", "tenant_id"),
		TableRoleMenu:           with("id", "role_id", "menu_id", "tenant_id"),
		TableMenu:               with("id", "name", "permission", "type", "sort", "parent_id", "path", "icon", "component", "component_name", "status", "visible", "keep_alive", "always_show"),
		TableDept:               with("id", "name", "parent_id", "sort", "leader_user_id", "phone", "email", "status", "tenant_id"),
		TablePost:               with("id", "code", "name", "sort", "status", "remark", "tenant_id"),
		TableUserPost:           with("id", "user_id", "post_id", "tenant_id"),
		TableDictType:           with("id", "name", "type", "status", "remark", "deleted_time"),
		TableDictData:           with("id", "sort", "label", "value", "dict_type", "status", "color_type", "css_class", "remark"),
		TableOAuth2Client:       with("id", "client_id", "secret", "name", "logo", "description", "status", "access_token_validity_seconds", "refresh_token_validity_seconds", "redirect_uris", "authorized_grant_types", "scopes", "auto_approve_scopes", "authorities", "resource_ids", "additional_information"),
		TableOAuth2AccessToken:  with("id", "user_id", "user_type", "user_info", "access_token", "refresh_token", "client_id", "scopes", "expires_time", "tenant_id"),
		TableOAuth2RefreshToken: with("id", "user_id", "refresh_token", "user_type", "client_id", "scopes", "expires_time", "tenant_id"),
		TableOAuth2Code:         with("id", "user_id", "user_type", "tenant_id"),
		TableLoginLog:           with("id", "log_type", "trace_id", "user_id", "user_type", "username", "result", "user_ip", "user_agent", "tenant_id"),
		TableOperateLog:         with("id", "trace_id", "user_id", "user_type", "type", "sub_type", "biz_id", "action", "success", "extra", "request_method", "request_url", "user_ip", "user_agent", "tenant_id"),
		TableNotice:             with("id", "title", "content", "type", "status", "tenant_id"),
		TableNotifyTemplate:     with("id", "name", "code", "nickname", "content", "type", "params", "status", "remark"),
		TableNotifyMessage:      with("id", "user_id", "user_type", "template_id", "template_code", "template_nickname", "template_content", "template_type", "template_params", "read_status", "read_time", "tenant_id"),
		TableSmsChannel:         with("id", "signature", "code", "status", "remark", "api_key", "api_secret", "callback_url"),
		TableSmsTemplate:        with("id", "type", "status", "code", "name", "content", "params", "remark", "api_template_id", "channel_id", "channel_code"),
		TableSmsLog:             with("id", "channel_id", "channel_code", "template_id", "template_code", "template_type", "template_content", "template_params", "api_template_id", "mobile", "user_id", "user_type", "send_status", "send_time", "api_send_code", "api_send_msg", "api_request_id", "api_serial_no", "receive_status", "receive_time", "api_receive_code", "api_receive_msg"),
		TableSmsCode:            with("id", "mobile", "code", "create_ip", "scene", "today_index", "used", "used_time", "used_ip"),
		TableMailAccount:        with("id", "mail", "username", "password", "host", "port", "ssl_enable", "starttls_enable", "timeout"),
		TableMailTemplate:       with("id", "name", "code", "account_id", "nickname", "title", "content", "params", "status", "remark"),
		TableMailLog:            with("id", "user_id", "user_type", "to_mails", "cc_mails", "bcc_mails", "account_id", "from_mail", "template_id", "template_code", "template_nickname", "template_title", "template_content", "template_params", "send_status", "send_time", "send_message_id", "send_exception"),
		TableSocialClient:       with("id", "name", "social_type", "user_type", "client_id", "client_secret", "agent_id", "public_key", "status", "tenant_id"),
		TableSocialUser:         with("id", "type", "openid", "token", "raw_token_info", "nickname", "avatar", "raw_user_info", "code", "state", "tenant_id"),
		TableSocialUserBind:     with("id", "user_id", "user_type", "social_type", "social_user_id", "tenant_id"),
	}
}
