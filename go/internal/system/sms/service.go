package sms

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

// Config 短信的配置。
type Config struct {
	// Location 服务的时区（Java LocalDateTime 的墙上时间，同数据库读写）。
	Location *time.Location
	// Code yudao.sms-code.*。
	Code CodeConfig
	// Client 渠道客户端的选项（测试时改写渠道地址）；Location 为空时取上面的 Location。
	Client ClientOptions
}

// Service 短信渠道、模板、日志、发送与验证码。
//
// Java 的 SmsClientFactory 按渠道编号缓存客户端（配置变化时刷新），模板按编码缓存在 Redis（sms_template，修改、删除时
// 清空）；Go 每次查库并新建客户端，经接口的结果相同（go/AGENTS.md 第 13 节）。
type Service struct {
	db      *gorm.DB
	redis   *goredis.Client
	config  Config
	options ClientOptions
	sending inflight
}

// NewService 构造短信服务。
func NewService(gdb *gorm.DB, redis *goredis.Client, config Config) *Service {
	if config.Location == nil {
		config.Location = time.Local
	}
	options := config.Client
	if options.Location == nil {
		options.Location = config.Location
	}
	if options.HTTP == nil {
		options.HTTP = NewHTTPClient()
	}
	return &Service{db: gdb, redis: redis, config: config, options: options}
}

// Wait 等待进行中的后台发送结束（停止服务时用），ctx 结束时不再等待：仍有在途的发送返回 false。ctx 已经结束（HTTP 排空
// 用完了共用的预算）而没有在途发送时返回 true，不误报「仍有短信在后台发送」。不留下等待的协程，可重复调用；之后照常
// 可以发起后台发送。
func (s *Service) Wait(ctx context.Context) bool {
	return s.sending.wait(ctx)
}

// inflight 在途的后台发送数，计数归零时关闭 idle。不用 sync.WaitGroup：它要求计数从 0 增加的 Add 先于 Wait，而停机
// 时 HTTP 排空超时（共用的预算用完）之后仍在执行的请求可能在 Wait 期间或之后再发起后台发送；WaitGroup.Wait 也没法
// 随 ctx 结束，只能另起协程等待，Wait 返回后协程仍在，与之后的 Add 构成数据竞争（修订前测试里过期 Wait 之后再发送，
// -race 实报）。
type inflight struct {
	mu    sync.Mutex
	count int
	idle  chan struct{} // count 从 0 变为 1 时新建，归零时关闭
	// expired 只供测试，生产为 nil：wait 走到 ctx 分支之后、锁内判断之前调用，用来在这两步之间确定地切换批次
	expired func()
}

func (f *inflight) add() {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.count == 0 {
		f.idle = make(chan struct{})
	}
	f.count++
}

func (f *inflight) done() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.count--
	if f.count == 0 {
		close(f.idle)
	}
}

// wait 等到计数归零（返回 true）；ctx 先结束时，等待开始时那一批已经结束（见 settled）也返回 true，否则 false。之后
// 新发起的发送不影响已经归零的这一次等待（同 WaitGroup）。
func (f *inflight) wait(ctx context.Context) bool {
	f.mu.Lock()
	if f.count == 0 {
		f.mu.Unlock()
		return true
	}
	idle := f.idle
	f.mu.Unlock()
	select {
	case <-idle:
		return true
	case <-ctx.Done():
	}
	if f.expired != nil {
		f.expired()
	}
	return f.settled(idle)
}

// settled 等待开始时那一批（idle）是否已经结束：计数此刻为零，或已开始新的一批（新的 idle 只在归零之后才建）。在锁内
// 一次判断：7e408d0 先在锁外查 idle、再在锁内读计数，旧的一批恰在两步之间归零、新的一批随即开始时返回 false。
func (f *inflight) settled(idle chan struct{}) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.count == 0 || f.idle != idle
}

func (s *Service) now() time.Time {
	return time.Now().In(s.config.Location)
}

func channelQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableSmsChannel), model.TableSmsChannel)
}

func templateQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableSmsTemplate), model.TableSmsTemplate)
}

func logQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableSmsLog), model.TableSmsLog)
}

func firstOf[T any](q *gorm.DB) (*T, error) {
	var rows []T
	if err := q.Order("id").Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// selectOne MyBatis-Plus selectOne：多于一行时报错（Java TooManyResultsException，按系统异常处理）。
func selectOne[T any](q *gorm.DB, what string) (*T, error) {
	var rows []T
	if err := q.Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("%s 有多行", what)
	}
}

// explicitID 请求里的 id（BeanUtils 同名复制后 insert 照写）：null 时为 0，由数据库自增。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}

// ========== 短信渠道 ==========

// CreateSmsChannel SmsChannelServiceImpl#createSmsChannel。
func (s *Service) CreateSmsChannel(ctx context.Context, operator *int64, req *SmsChannelSaveReqVO) (int64, error) {
	row := &model.SmsChannel{
		ID: explicitID(req.ID), Signature: *req.Signature, Code: *req.Code, Status: int(*req.Status), Remark: req.Remark,
		APIKey: *req.APIKey, APISecret: req.APISecret, CallbackURL: req.CallbackURL,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableSmsChannel, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateSmsChannel SmsChannelServiceImpl#updateSmsChannel：id 为 null 时查不到，报渠道不存在；null 字段不写。
func (s *Service) UpdateSmsChannel(ctx context.Context, operator *int64, req *SmsChannelSaveReqVO) error {
	if _, err := s.validateSmsChannelExists(ctx, req.ID); err != nil {
		return err
	}
	values := map[string]any{"signature": *req.Signature, "code": *req.Code, "status": *req.Status, "api_key": *req.APIKey}
	db.SetIfNotNil(values, "remark", req.Remark)
	db.SetIfNotNil(values, "api_secret", req.APISecret)
	db.SetIfNotNil(values, "callback_url", req.CallbackURL)
	_, err := db.Updates(channelQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteSmsChannel SmsChannelServiceImpl#deleteSmsChannel：先校验存在，再校验没有模板使用该渠道。
func (s *Service) DeleteSmsChannel(ctx context.Context, operator *int64, id int64) error {
	if _, err := s.validateSmsChannelExists(ctx, &id); err != nil {
		return err
	}
	if err := s.validateChannelHasNoTemplate(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(channelQuery(ctx, s.db).Where("id = ?", id), model.TableSmsChannel, operator)
	return err
}

// DeleteSmsChannelList SmsChannelServiceImpl#deleteSmsChannelList：不校验存在，逐个校验没有模板使用（null 成员的
// `channel_id = null` 匹配不到行），再批量删除；空集合不删。
func (s *Service) DeleteSmsChannelList(ctx context.Context, operator *int64, ids []int64) error {
	for _, id := range ids {
		if err := s.validateChannelHasNoTemplate(ctx, id); err != nil {
			return err
		}
	}
	if len(ids) == 0 {
		return nil
	}
	_, err := db.MarkDeletedBy(channelQuery(ctx, s.db).Where("id IN ?", ids), model.TableSmsChannel, operator)
	return err
}

func (s *Service) validateChannelHasNoTemplate(ctx context.Context, channelID int64) error {
	var count int64
	if err := templateQuery(ctx, s.db).Where("channel_id = ?", channelID).Count(&count).Error; err != nil {
		return err
	}
	if count > 0 {
		return exception.New(enums.SmsChannelHasChildren)
	}
	return nil
}

func (s *Service) validateSmsChannelExists(ctx context.Context, id *int64) (*model.SmsChannel, error) {
	if id == nil {
		return nil, exception.New(enums.SmsChannelNotExists)
	}
	channel, err := s.GetSmsChannel(ctx, *id)
	if err != nil {
		return nil, err
	}
	if channel == nil {
		return nil, exception.New(enums.SmsChannelNotExists)
	}
	return channel, nil
}

// GetSmsChannel SmsChannelServiceImpl#getSmsChannel。
func (s *Service) GetSmsChannel(ctx context.Context, id int64) (*model.SmsChannel, error) {
	return firstOf[model.SmsChannel](channelQuery(ctx, s.db).Where("id = ?", id))
}

// GetSmsChannelList SmsChannelController#getSimpleSmsChannelList：全部渠道（含关闭的），按编号排序。
func (s *Service) GetSmsChannelList(ctx context.Context) ([]model.SmsChannel, error) {
	var rows []model.SmsChannel
	err := channelQuery(ctx, s.db).Order("id").Find(&rows).Error
	return rows, err
}

// GetSmsChannelPage SmsChannelMapper#selectPage。
func (s *Service) GetSmsChannelPage(ctx context.Context, req *SmsChannelPageReqVO) (web.PageResult[SmsChannelRespVO], error) {
	var rows []model.SmsChannel
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(channelQuery(ctx, s.db), "signature", req.Signature)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[SmsChannelRespVO]{}, err
	}
	return web.MapPage(total, rows, ChannelRespOf), nil
}

// propertiesOf SmsChannelServiceImpl#getSmsClient：BeanUtils 把渠道复制成 SmsChannelProperties。
func propertiesOf(channel *model.SmsChannel) ChannelProperties {
	signature, apiKey := channel.Signature, channel.APIKey
	return ChannelProperties{
		ID: channel.ID, Signature: &signature, Code: channel.Code, APIKey: &apiKey, APISecret: channel.APISecret,
		CallbackURL: channel.CallbackURL,
	}
}

// clientOfChannel SmsChannelServiceImpl#getSmsClient(id)：渠道不存在时 Java 空指针。
func (s *Service) clientOfChannel(ctx context.Context, channelID int64) (Client, *model.SmsChannel, error) {
	channel, err := s.GetSmsChannel(ctx, channelID)
	if err != nil {
		return nil, nil, err
	}
	if channel == nil {
		return nil, nil, fmt.Errorf("短信渠道 %d 不存在，无法创建客户端", channelID)
	}
	client, err := NewClient(propertiesOf(channel), s.options)
	if err != nil {
		return nil, nil, err
	}
	return client, channel, nil
}

// clientOfCode SmsClientFactoryImpl 构造时按渠道编码建的客户端（apiKey「default default」、apiSecret「default」），
// 只用来解析回调。
func (s *Service) clientOfCode(code string) (Client, error) {
	apiKey, apiSecret := "default default", "default"
	return NewClient(ChannelProperties{Code: code, APIKey: &apiKey, APISecret: &apiSecret}, s.options)
}

// ========== 短信模板 ==========

// CreateSmsTemplate SmsTemplateServiceImpl#createSmsTemplate：校验渠道 → 编码唯一 → 渠道侧模板；参数名从内容解析，
// 渠道编码取自渠道。
func (s *Service) CreateSmsTemplate(ctx context.Context, operator *int64, req *SmsTemplateSaveReqVO) (int64, error) {
	channel, err := s.validateTemplateChannel(ctx, *req.ChannelID)
	if err != nil {
		return 0, err
	}
	if err := s.validateTemplateCodeDuplicate(ctx, nil, *req.Code); err != nil {
		return 0, err
	}
	if err := s.validateAPITemplate(ctx, *req.ChannelID, *req.APITemplateID); err != nil {
		return 0, err
	}
	params := notify.EncodeParams(notify.ParseTemplateContentParams(*req.Content))
	row := &model.SmsTemplate{
		ID: explicitID(req.ID), Type: int(*req.Type), Status: int(*req.Status), Code: *req.Code, Name: *req.Name,
		Content: *req.Content, Params: &params, Remark: req.Remark, APITemplateID: *req.APITemplateID,
		ChannelID: *req.ChannelID, ChannelCode: channel.Code,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableSmsTemplate, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateSmsTemplate SmsTemplateServiceImpl#updateSmsTemplate：校验存在 → 渠道 → 编码唯一 → 渠道侧模板；remark 为 null
// 时不写。
func (s *Service) UpdateSmsTemplate(ctx context.Context, operator *int64, req *SmsTemplateSaveReqVO) error {
	if req.ID == nil {
		return exception.New(enums.SmsTemplateNotExists)
	}
	if err := s.validateTemplateExists(ctx, *req.ID); err != nil {
		return err
	}
	channel, err := s.validateTemplateChannel(ctx, *req.ChannelID)
	if err != nil {
		return err
	}
	if err := s.validateTemplateCodeDuplicate(ctx, req.ID, *req.Code); err != nil {
		return err
	}
	if err := s.validateAPITemplate(ctx, *req.ChannelID, *req.APITemplateID); err != nil {
		return err
	}
	values := map[string]any{
		"type": *req.Type, "status": *req.Status, "code": *req.Code, "name": *req.Name, "content": *req.Content,
		"params":          notify.EncodeParams(notify.ParseTemplateContentParams(*req.Content)),
		"api_template_id": *req.APITemplateID, "channel_id": *req.ChannelID, "channel_code": channel.Code,
	}
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err = db.Updates(templateQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteSmsTemplate SmsTemplateServiceImpl#deleteSmsTemplate。
func (s *Service) DeleteSmsTemplate(ctx context.Context, operator *int64, id int64) error {
	if err := s.validateTemplateExists(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id = ?", id), model.TableSmsTemplate, operator)
	return err
}

// DeleteSmsTemplateList SmsTemplateServiceImpl#deleteSmsTemplateList：不校验存在，空集合不删。
func (s *Service) DeleteSmsTemplateList(ctx context.Context, operator *int64, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id IN ?", ids), model.TableSmsTemplate, operator)
	return err
}

func (s *Service) validateTemplateExists(ctx context.Context, id int64) error {
	found, err := s.GetSmsTemplate(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.SmsTemplateNotExists)
	}
	return nil
}

// GetSmsTemplate SmsTemplateServiceImpl#getSmsTemplate。
func (s *Service) GetSmsTemplate(ctx context.Context, id int64) (*model.SmsTemplate, error) {
	return firstOf[model.SmsTemplate](templateQuery(ctx, s.db).Where("id = ?", id))
}

// templateByCode SmsTemplateMapper#selectByCode（selectOne）。
func (s *Service) templateByCode(ctx context.Context, code string) (*model.SmsTemplate, error) {
	return selectOne[model.SmsTemplate](templateQuery(ctx, s.db).Where("code = ?", code), "短信模板编码 "+code)
}

// GetSmsTemplatePage SmsTemplateMapper#selectPage。
func (s *Service) GetSmsTemplatePage(ctx context.Context, req *SmsTemplatePageReqVO) (web.PageResult[SmsTemplateRespVO], error) {
	var rows []model.SmsTemplate
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(templateQuery(ctx, s.db), "type", req.Type)
		q = db.EqIfPresent(q, "status", req.Status)
		q = db.LikeIfPresent(q, "code", req.Code)
		q = db.LikeIfPresent(q, "content", req.Content)
		q = db.LikeIfPresent(q, "api_template_id", req.APITemplateID)
		q = db.EqIfPresent(q, "channel_id", req.ChannelID)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[SmsTemplateRespVO]{}, err
	}
	list := make([]SmsTemplateRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := TemplateRespOf(row)
		if err != nil {
			return web.PageResult[SmsTemplateRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[SmsTemplateRespVO]{List: list, Total: web.Long(total)}, nil
}

// GetSmsTemplateListByStatus SmsTemplateMapper#selectListByStatus（按主键顺序）。Java 读整行，任一行的 params 不是字符串数组
// 时按系统异常（实跑：output/opus56-go/bus-probe）。
func (s *Service) GetSmsTemplateListByStatus(ctx context.Context, status int) ([]model.SmsTemplate, error) {
	var rows []model.SmsTemplate
	if err := templateQuery(ctx, s.db).Where("status = ?", status).Order("id").Find(&rows).Error; err != nil {
		return nil, err
	}
	for _, row := range rows {
		if _, err := notify.DecodeParams(row.Params); err != nil {
			return nil, err
		}
	}
	return rows, nil
}

// validateTemplateChannel SmsTemplateServiceImpl#validateSmsChannel：渠道不存在、或状态为关闭（1）时报错。
func (s *Service) validateTemplateChannel(ctx context.Context, channelID int64) (*model.SmsChannel, error) {
	channel, err := s.GetSmsChannel(ctx, channelID)
	if err != nil {
		return nil, err
	}
	if channel == nil {
		return nil, exception.New(enums.SmsChannelNotExists)
	}
	if channel.Status == commonenums.StatusDisable {
		return nil, exception.New(enums.SmsChannelDisable)
	}
	return channel, nil
}

// validateTemplateCodeDuplicate SmsTemplateServiceImpl#validateSmsTemplateCodeDuplicate（selectByCode 为 selectOne）。
func (s *Service) validateTemplateCodeDuplicate(ctx context.Context, id *int64, code string) error {
	found, err := s.templateByCode(ctx, code)
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.SmsTemplateCodeDuplicate, code)
	}
	return nil
}

// validateAPITemplate SmsTemplateServiceImpl#validateApiTemplate：建客户端失败（渠道配置不合法）按系统异常；查询渠道侧
// 模板失败报 1_002_012_002（原因取 ExceptionUtil.getRootCauseMessage）；查不到、审核中、不通过分别报错，其它审核状态
// 按系统异常（Assert.equals）。
func (s *Service) validateAPITemplate(ctx context.Context, channelID int64, apiTemplateID string) error {
	client, _, err := s.clientOfChannel(ctx, channelID)
	if err != nil {
		return err
	}
	template, err := client.GetSmsTemplate(ctx, apiTemplateID)
	if err != nil {
		return exception.New(enums.SmsTemplateAPIError, rootCauseMessage(err))
	}
	if template == nil {
		return exception.New(enums.SmsTemplateAPINotFound)
	}
	switch {
	case template.AuditStatus != nil && *template.AuditStatus == enums.SmsTemplateAuditStatusChecking:
		return exception.New(enums.SmsTemplateAPIAuditChecking)
	case template.AuditStatus != nil && *template.AuditStatus == enums.SmsTemplateAuditStatusFail:
		reason := "null"
		if template.AuditReason != nil {
			reason = *template.AuditReason
		}
		return exception.New(enums.SmsTemplateAPIAuditFail, reason)
	case template.AuditStatus == nil || *template.AuditStatus != enums.SmsTemplateAuditStatusSuccess:
		return fmt.Errorf("短信模板(%s) 审核状态(%v) 不正确", apiTemplateID, template.AuditStatus)
	}
	return nil
}

// rootCauseMessage ExceptionUtil.getRootCauseMessage：带 Java 类名的错误为「类名: 消息」，其它为 Go 的错误文案。
func rootCauseMessage(err error) string {
	var javaErr *JavaError
	if errors.As(err, &javaErr) {
		return javaErr.Error()
	}
	return err.Error()
}
