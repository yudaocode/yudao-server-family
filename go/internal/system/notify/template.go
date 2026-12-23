// Package notify 站内信，对应 Java NotifyTemplateController、NotifyMessageController 与 NotifyTemplateServiceImpl、
// NotifySendServiceImpl、NotifyMessageServiceImpl。
//
// system_notify_template 标注 @TenantIgnore，所有租户共用；system_notify_message 继承 BaseDO，按租户隔离，发送时写入当前
// 请求的租户。Java 按编码取模板时经 Redis 缓存（@Cacheable notify_template），模板的修改、删除清空整个缓存；Go 每次查库，
// 经接口的读写结果相同（go/AGENTS.md 第 13 节）。
package notify

import (
	"context"
	"fmt"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 站内信模板、发送与消息。
type Service struct {
	db *gorm.DB
}

// NewService 构造站内信服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func templateQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableNotifyTemplate), model.TableNotifyTemplate)
}

// firstTemplate 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstTemplate(q *gorm.DB) (*model.NotifyTemplate, error) {
	return db.SelectOne[model.NotifyTemplate](q)
}

// CreateNotifyTemplate NotifyTemplateServiceImpl#createNotifyTemplate：请求里带 id 时照写（BeanUtils 同名复制），参数名从内容解析。
func (s *Service) CreateNotifyTemplate(ctx context.Context, operator *int64, req *NotifyTemplateSaveReqVO) (int64, error) {
	if err := s.validateCodeDuplicate(ctx, nil, *req.Code); err != nil {
		return 0, err
	}
	params := EncodeParams(ParseTemplateContentParams(*req.Content))
	row := &model.NotifyTemplate{
		ID: explicitID(req.ID), Name: *req.Name, Code: *req.Code, Type: int(*req.Type), Nickname: *req.Nickname,
		Content: *req.Content, Params: &params, Status: int(*req.Status), Remark: req.Remark,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableNotifyTemplate, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateNotifyTemplate NotifyTemplateServiceImpl#updateNotifyTemplate：id 为 null 时 selectById 查不到，报模板不存在；
// remark 为 null 时不写。
func (s *Service) UpdateNotifyTemplate(ctx context.Context, operator *int64, req *NotifyTemplateSaveReqVO) error {
	if req.ID == nil {
		return exception.New(enums.NotifyTemplateNotExists)
	}
	if err := s.validateTemplateExists(ctx, *req.ID); err != nil {
		return err
	}
	if err := s.validateCodeDuplicate(ctx, req.ID, *req.Code); err != nil {
		return err
	}
	values := map[string]any{
		"name": *req.Name, "code": *req.Code, "type": *req.Type, "nickname": *req.Nickname, "content": *req.Content,
		"params": EncodeParams(ParseTemplateContentParams(*req.Content)), "status": *req.Status,
	}
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(templateQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteNotifyTemplate NotifyTemplateServiceImpl#deleteNotifyTemplate：deleteById 逻辑删除，同时写 updater 与 update_time。
func (s *Service) DeleteNotifyTemplate(ctx context.Context, id int64, operator *int64) error {
	if err := s.validateTemplateExists(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id = ?", id), model.TableNotifyTemplate, operator)
	return err
}

// DeleteNotifyTemplateList NotifyTemplateServiceImpl#deleteNotifyTemplateList：deleteByIds，不校验是否存在，
// 同时写 updater 与 update_time。
func (s *Service) DeleteNotifyTemplateList(ctx context.Context, ids []int64, operator *int64) error {
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id IN ?", ids), model.TableNotifyTemplate, operator)
	return err
}

// GetNotifyTemplate NotifyTemplateServiceImpl#getNotifyTemplate。
func (s *Service) GetNotifyTemplate(ctx context.Context, id int64) (*model.NotifyTemplate, error) {
	return firstTemplate(templateQuery(ctx, s.db).Where("id = ?", id))
}

// GetNotifyTemplatePage NotifyTemplateMapper#selectPage。
func (s *Service) GetNotifyTemplatePage(ctx context.Context, req *NotifyTemplatePageReqVO) (web.PageResult[NotifyTemplateRespVO], error) {
	var rows []model.NotifyTemplate
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(templateQuery(ctx, s.db), "code", req.Code)
		q = db.LikeIfPresent(q, "name", req.Name)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[NotifyTemplateRespVO]{}, err
	}
	list := make([]NotifyTemplateRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := TemplateRespOf(row)
		if err != nil {
			return web.PageResult[NotifyTemplateRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[NotifyTemplateRespVO]{List: list, Total: web.Long(total)}, nil
}

// GetNotifyTemplateListByStatus NotifyTemplateMapper#selectListByStatus（按主键顺序）。Java 读整行，任一行的 params 不是字符串数组
// 时按系统异常（实跑：output/opus56-go/bus-probe）。
func (s *Service) GetNotifyTemplateListByStatus(ctx context.Context, status int) ([]model.NotifyTemplate, error) {
	var rows []model.NotifyTemplate
	if err := templateQuery(ctx, s.db).Where("status = ?", status).Order("id").Find(&rows).Error; err != nil {
		return nil, err
	}
	for _, row := range rows {
		if _, err := DecodeParams(row.Params); err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func (s *Service) validateTemplateExists(ctx context.Context, id int64) error {
	found, err := s.GetNotifyTemplate(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.NotifyTemplateNotExists)
	}
	return nil
}

// validateCodeDuplicate NotifyTemplateServiceImpl#validateNotifyTemplateCodeDuplicate：库里已有多行时按系统异常（selectOne）。
func (s *Service) validateCodeDuplicate(ctx context.Context, id *int64, code string) error {
	found, err := firstTemplate(templateQuery(ctx, s.db).Where("code = ?", code))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.NotifyTemplateCodeDuplicate, code)
	}
	return nil
}

// templateByCode NotifyTemplateMapper#selectByCode（selectOne）：多于一行未删除的同编码模板时返回错误（Java
// TooManyResultsException，按系统异常处理）。
func (s *Service) templateByCode(ctx context.Context, code string) (*model.NotifyTemplate, error) {
	var rows []model.NotifyTemplate
	if err := templateQuery(ctx, s.db).Where("code = ?", code).Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("有多个未删除的站内信模板编码 %q", code)
	}
}

// SendSingleNotify NotifySendServiceImpl#sendSingleNotify：模板关闭时不发送、返回 nil；参数按模板内容里的参数名逐个校验
// 不为 null；内容按 StrUtil.format 格式化。templateParams 为 null 而模板有参数时 Java 空指针，没有参数时写库违反
// template_params 的 NOT NULL，都按系统异常。
func (s *Service) SendSingleNotify(ctx context.Context, ts tenant.Scope, operator *int64, userID int64, userType int, code string, templateParams json.Value) (*int64, error) {
	template, err := s.templateByCode(ctx, code)
	if err != nil {
		return nil, err
	}
	if template == nil {
		return nil, exception.New(enums.NotifyTemplateNotExists)
	}
	if template.Status == commonenums.StatusDisable {
		return nil, nil
	}
	params, err := DecodeParams(template.Params)
	if err != nil {
		return nil, err
	}
	if params == nil {
		return nil, fmt.Errorf("站内信模板 %d 的 params 为 null", template.ID)
	}
	for _, key := range params {
		if templateParams.IsNull() {
			return nil, fmt.Errorf("站内信模板 %s 有参数，templateParams 为 null", code)
		}
		// 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
		if key == nil {
			return nil, exception.New(enums.NotifySendTemplateParamMiss, "null")
		}
		if templateParams.Get(*key).IsNull() {
			return nil, exception.New(enums.NotifySendTemplateParamMiss, *key)
		}
	}
	content := FormatContent(template.Content, templateParams)
	tenantID, err := ts.InsertID()
	if err != nil {
		return nil, err
	}
	row := &model.NotifyMessage{
		UserID: userID, UserType: userType, TemplateID: template.ID, TemplateCode: template.Code,
		TemplateType: template.Type, TemplateNickname: template.Nickname, TemplateContent: content,
		ReadStatus: false, TenantID: tenantID,
	}
	if !templateParams.IsNull() {
		stored := templateParams.JSON()
		row.TemplateParams = &stored
	}
	// templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableNotifyMessage, row, operator); err != nil {
		return nil, err
	}
	return &row.ID, nil
}

// sendUserType NotifyTemplateController#sendNotify：只有会员（1）按会员发送，其它都按管理员。
func sendUserType(userType int32) int {
	if userType == commonenums.UserTypeMember {
		return commonenums.UserTypeMember
	}
	return commonenums.UserTypeAdmin
}

// explicitID 请求里的 id：null 时为 0，由数据库自增（MySQL 对 0 同样自增）。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}
