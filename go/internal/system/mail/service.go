// Package mail 邮件，对应 Java MailAccountController、MailTemplateController、MailLogController 与 MailAccountServiceImpl、
// MailTemplateServiceImpl、MailLogServiceImpl、MailSendServiceImpl。
package mail

import (
	"context"
	"fmt"
	"log/slog"
	"runtime/debug"
	"strings"
	"sync"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/hutool"
	"yudao-server-family/go/internal/framework/javajson"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

// 邮件发送状态（MailSendStatusEnum）。
const (
	SendStatusInit    = 0
	SendStatusSuccess = 10
	SendStatusFailure = 20
	SendStatusIgnore  = 30
)

// Config 邮件的配置。
type Config struct {
	// Location 服务的时区（发送时间按它的墙上时间写库）。
	Location *time.Location
	// SMTP 发送选项（测试时指定信任的根证书等）。
	SMTP SMTPOptions
}

// UserMailLookup 按用户编号与类型取邮箱（MailSendServiceImpl#getUserMail）。
type UserMailLookup func(ctx context.Context, userID int64, userType int) (*string, error)

// Service 邮件账号、模板、日志与发送。
//
// Java 按编号缓存账号（Redis mail_account）、按编码缓存模板（Redis mail_template），修改、删除时清理；Go 每次查库，经接口的
// 结果相同（go/AGENTS.md 第 13 节）。
type Service struct {
	db      *gorm.DB
	config  Config
	sending inflight
	// stopped 停止服务时取消，正在进行的后台发送随之关闭连接
	stopped context.Context
	stop    context.CancelFunc
}

// NewService 构造邮件服务。
func NewService(gdb *gorm.DB, config Config) *Service {
	if config.Location == nil {
		config.Location = time.Local
	}
	stopped, stop := context.WithCancel(context.Background())
	return &Service{db: gdb, config: config, stopped: stopped, stop: stop}
}

// stopGrace 停止服务时取消后台发送后，再等它们收尾的时间。
const stopGrace = time.Second

// Wait 等待进行中的后台发送结束（停止服务时用）。ctx 结束时取消仍在进行的发送（关闭 SMTP 连接，日志保持 INIT，与 Java
// 进程退出时一样），再最多等 stopGrace 让它们退出，返回 false。ctx 已经结束而没有在途发送时返回 true，不误报，也不取消
// 之后的发送。不留下等待的协程（见 inflight）。
func (s *Service) Wait(ctx context.Context) bool {
	if s.sending.wait(ctx) {
		return true
	}
	s.stop()
	grace, cancel := context.WithTimeout(context.Background(), stopGrace)
	defer cancel()
	s.sending.wait(grace)
	return false
}

// inflight 在途的后台发送数，计数归零时关闭 idle。不用 sync.WaitGroup：它要求计数从 0 增加的 Add 先于 Wait，而停机
// 时 HTTP 排空超时之后仍在执行的请求可能在 Wait 期间或之后再发起发送；WaitGroup.Wait 也没法随 ctx 结束，只能另起协程
// 等待，Wait 返回后协程仍在，与之后的 Add 构成数据竞争（同短信 sms.inflight）。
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

func accountQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableMailAccount), model.TableMailAccount)
}

func templateQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableMailTemplate), model.TableMailTemplate)
}

func logQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableMailLog), model.TableMailLog)
}

func firstOf[T any](q *gorm.DB) (*T, error) {
	var rows []T
	if err := q.Order("id").Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// explicitID 请求里的 id（BeanUtils 同名复制后 insert 照写）：null 时为 0，由数据库自增。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}

// ========== 邮箱账号 ==========

// CreateMailAccount MailAccountServiceImpl#createMailAccount。
func (s *Service) CreateMailAccount(ctx context.Context, operator *int64, req *MailAccountSaveReqVO) (int64, error) {
	row := &model.MailAccount{
		ID: explicitID(req.ID), Mail: *req.Mail, Username: *req.Username, Password: *req.Password, Host: *req.Host,
		Port: int(*req.Port), SslEnable: db.Bit(*req.SslEnable), StarttlsEnable: db.Bit(*req.StarttlsEnable),
		Timeout: int(*req.Timeout),
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableMailAccount, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateMailAccount MailAccountServiceImpl#updateMailAccount：id 为 null 时查不到，报账号不存在。
func (s *Service) UpdateMailAccount(ctx context.Context, operator *int64, req *MailAccountSaveReqVO) error {
	if err := s.validateMailAccountExists(ctx, req.ID); err != nil {
		return err
	}
	values := map[string]any{
		"mail": *req.Mail, "username": *req.Username, "password": *req.Password, "host": *req.Host, "port": *req.Port,
		"ssl_enable": db.Bit(*req.SslEnable), "starttls_enable": db.Bit(*req.StarttlsEnable), "timeout": *req.Timeout,
	}
	_, err := db.Updates(accountQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteMailAccount MailAccountServiceImpl#deleteMailAccount：先校验存在，再校验没有模板使用该账号。
func (s *Service) DeleteMailAccount(ctx context.Context, operator *int64, id int64) error {
	if err := s.validateMailAccountExists(ctx, &id); err != nil {
		return err
	}
	if err := s.validateAccountHasNoTemplate(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(accountQuery(ctx, s.db).Where("id = ?", id), model.TableMailAccount, operator)
	return err
}

// DeleteMailAccountList MailAccountServiceImpl#deleteMailAccountList：不校验存在，逐个校验没有模板使用，空集合不删。
func (s *Service) DeleteMailAccountList(ctx context.Context, operator *int64, ids []int64) error {
	for _, id := range ids {
		if err := s.validateAccountHasNoTemplate(ctx, id); err != nil {
			return err
		}
	}
	if len(ids) == 0 {
		return nil
	}
	_, err := db.MarkDeletedBy(accountQuery(ctx, s.db).Where("id IN ?", ids), model.TableMailAccount, operator)
	return err
}

func (s *Service) validateAccountHasNoTemplate(ctx context.Context, accountID int64) error {
	var count int64
	if err := templateQuery(ctx, s.db).Where("account_id = ?", accountID).Count(&count).Error; err != nil {
		return err
	}
	if count > 0 {
		return exception.New(enums.MailAccountRelateTemplateExists)
	}
	return nil
}

func (s *Service) validateMailAccountExists(ctx context.Context, id *int64) error {
	if id == nil {
		return exception.New(enums.MailAccountNotExists)
	}
	found, err := s.GetMailAccount(ctx, *id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.MailAccountNotExists)
	}
	return nil
}

// GetMailAccount MailAccountServiceImpl#getMailAccount。
func (s *Service) GetMailAccount(ctx context.Context, id int64) (*model.MailAccount, error) {
	return firstOf[model.MailAccount](accountQuery(ctx, s.db).Where("id = ?", id))
}

// GetMailAccountList MailAccountServiceImpl#getMailAccountList（selectList，按主键顺序）。
func (s *Service) GetMailAccountList(ctx context.Context) ([]model.MailAccount, error) {
	var rows []model.MailAccount
	err := accountQuery(ctx, s.db).Order("id").Find(&rows).Error
	return rows, err
}

// GetMailAccountPage MailAccountMapper#selectPage。
func (s *Service) GetMailAccountPage(ctx context.Context, req *MailAccountPageReqVO) (web.PageResult[MailAccountRespVO], error) {
	var rows []model.MailAccount
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(accountQuery(ctx, s.db), "mail", req.Mail)
		return db.LikeIfPresent(q, "username", req.Username)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[MailAccountRespVO]{}, err
	}
	return web.MapPage(total, rows, AccountRespOf), nil
}

// ========== 邮件模板 ==========

// parseTitleAndContentParams MailTemplateServiceImpl#parseTemplateTitleAndContentParams：标题的参数名（可重复）在前，
// 再接内容里标题没有的参数名（内容内部同样去重）。
func parseTitleAndContentParams(title, content string) []string {
	params := notify.ParseTemplateContentParams(title)
	for _, param := range notify.ParseTemplateContentParams(content) {
		found := false
		for _, existing := range params {
			if existing == param {
				found = true
				break
			}
		}
		if !found {
			params = append(params, param)
		}
	}
	return params
}

// CreateMailTemplate MailTemplateServiceImpl#createMailTemplate：编码唯一，不校验账号是否存在。
func (s *Service) CreateMailTemplate(ctx context.Context, operator *int64, req *MailTemplateSaveReqVO) (int64, error) {
	if err := s.validateCodeUnique(ctx, nil, *req.Code); err != nil {
		return 0, err
	}
	params := notify.EncodeParams(parseTitleAndContentParams(*req.Title, *req.Content))
	row := &model.MailTemplate{
		ID: explicitID(req.ID), Name: *req.Name, Code: *req.Code, AccountID: *req.AccountID, Nickname: req.Nickname,
		Title: *req.Title, Content: *req.Content, Params: &params, Status: int(*req.Status), Remark: req.Remark,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableMailTemplate, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateMailTemplate MailTemplateServiceImpl#updateMailTemplate：校验存在 → 编码唯一；nickname、remark 为 null 时不写。
func (s *Service) UpdateMailTemplate(ctx context.Context, operator *int64, req *MailTemplateSaveReqVO) error {
	if req.ID == nil {
		return exception.New(enums.MailTemplateNotExists)
	}
	if err := s.validateTemplateExists(ctx, *req.ID); err != nil {
		return err
	}
	if err := s.validateCodeUnique(ctx, req.ID, *req.Code); err != nil {
		return err
	}
	values := map[string]any{
		"name": *req.Name, "code": *req.Code, "account_id": *req.AccountID, "title": *req.Title, "content": *req.Content,
		"params": notify.EncodeParams(parseTitleAndContentParams(*req.Title, *req.Content)), "status": *req.Status,
	}
	db.SetIfNotNil(values, "nickname", req.Nickname)
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(templateQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// validateCodeUnique MailTemplateServiceImpl#validateCodeUnique（selectByCode 为 selectOne，多行时报错）。
func (s *Service) validateCodeUnique(ctx context.Context, id *int64, code string) error {
	found, err := s.templateByCode(ctx, code)
	if err != nil || found == nil {
		return err
	}
	if id == nil || *id != found.ID {
		return exception.New(enums.MailTemplateCodeExists, code)
	}
	return nil
}

// DeleteMailTemplate MailTemplateServiceImpl#deleteMailTemplate。
func (s *Service) DeleteMailTemplate(ctx context.Context, operator *int64, id int64) error {
	if err := s.validateTemplateExists(ctx, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id = ?", id), model.TableMailTemplate, operator)
	return err
}

// DeleteMailTemplateList MailTemplateServiceImpl#deleteMailTemplateList：不校验存在，空集合不删。
func (s *Service) DeleteMailTemplateList(ctx context.Context, operator *int64, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := db.MarkDeletedBy(templateQuery(ctx, s.db).Where("id IN ?", ids), model.TableMailTemplate, operator)
	return err
}

func (s *Service) validateTemplateExists(ctx context.Context, id int64) error {
	found, err := s.GetMailTemplate(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.MailTemplateNotExists)
	}
	return nil
}

// GetMailTemplate MailTemplateServiceImpl#getMailTemplate。
func (s *Service) GetMailTemplate(ctx context.Context, id int64) (*model.MailTemplate, error) {
	return firstOf[model.MailTemplate](templateQuery(ctx, s.db).Where("id = ?", id))
}

// templateByCode MailTemplateMapper#selectByCode（selectOne：多于一行时报错，按系统异常处理）。
func (s *Service) templateByCode(ctx context.Context, code string) (*model.MailTemplate, error) {
	var rows []model.MailTemplate
	if err := templateQuery(ctx, s.db).Where("code = ?", code).Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("邮件模板编码 %s 有多行", code)
	}
}

// GetMailTemplatePage MailTemplateMapper#selectPage。
func (s *Service) GetMailTemplatePage(ctx context.Context, req *MailTemplatePageReqVO) (web.PageResult[MailTemplateRespVO], error) {
	var rows []model.MailTemplate
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(templateQuery(ctx, s.db), "status", req.Status)
		q = db.LikeIfPresent(q, "code", req.Code)
		q = db.LikeIfPresent(q, "name", req.Name)
		q = db.EqIfPresent(q, "account_id", req.AccountID)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[MailTemplateRespVO]{}, err
	}
	list := make([]MailTemplateRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := TemplateRespOf(row)
		if err != nil {
			return web.PageResult[MailTemplateRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[MailTemplateRespVO]{List: list, Total: web.Long(total)}, nil
}

// GetMailTemplateListByStatus MailTemplateMapper#selectListByStatus（按主键顺序）。
func (s *Service) GetMailTemplateListByStatus(ctx context.Context, status int) ([]model.MailTemplate, error) {
	var rows []model.MailTemplate
	err := templateQuery(ctx, s.db).Where("status = ?", status).Order("id").Find(&rows).Error
	return rows, err
}

// ========== 邮件日志 ==========

// GetMailLog MailLogServiceImpl#getMailLog。
func (s *Service) GetMailLog(ctx context.Context, id int64) (*model.MailLog, error) {
	return firstOf[model.MailLog](logQuery(ctx, s.db).Where("id = ?", id))
}

// GetMailLogPage MailLogMapper#selectPage：toMail 按 Hutool StrUtil.isNotBlank（NBSP、U+3000、U+FEFF 等也算空白）非空白时
// 按 MyBatisUtils.findInSet（db.FindInSet）精确匹配（值不去空白）。
func (s *Service) GetMailLogPage(ctx context.Context, req *MailLogPageReqVO) (web.PageResult[MailLogRespVO], error) {
	var rows []model.MailLog
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(logQuery(ctx, s.db), "user_id", req.UserID)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		q = db.EqIfPresent(q, "account_id", req.AccountID)
		q = db.EqIfPresent(q, "template_id", req.TemplateID)
		q = db.EqIfPresent(q, "send_status", req.SendStatus)
		q = db.BetweenIfPresent(q, "send_time", req.SendTime[0], req.SendTime[1])
		if req.ToMail != nil && !hutool.IsBlank(*req.ToMail) {
			q = q.Where(db.FindInSet(s.db, "to_mails"), *req.ToMail)
		}
		return q
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[MailLogRespVO]{}, err
	}
	list := make([]MailLogRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := LogRespOf(row)
		if err != nil {
			return web.PageResult[MailLogRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[MailLogRespVO]{List: list, Total: web.Long(total)}, nil
}

// ========== 发送 ==========

// SendSingleMailToAdmin MailSendService#sendSingleMailToAdmin。
func (s *Service) SendSingleMailToAdmin(ctx context.Context, operator *int64, userID *int64, lookup UserMailLookup,
	toMails, ccMails, bccMails []*string, templateCode string, templateParams javajson.Value) (int64, error) {
	userType := security.UserTypeAdmin
	return s.SendSingleMail(ctx, operator, toMails, ccMails, bccMails, userID, &userType, lookup, templateCode, templateParams)
}

// SendSingleMail MailSendServiceImpl#sendSingleMail：模板 → 账号 → 参数；用户自己的邮箱（合法时）排在收件人最前，
// 非法邮箱按 Hutool Validator.isEmail 丢弃并去重；没有收件人时报 1_002_025_001。模板开启时写 INIT 日志并在后台发送，
// 否则写 IGNORE 日志不发送。日志的 template_title 是模板原标题，正文是替换参数并经 Jsoup 处理后的 HTML。
func (s *Service) SendSingleMail(ctx context.Context, operator *int64, toMails, ccMails, bccMails []*string,
	userID *int64, userType *int, lookup UserMailLookup, templateCode string, templateParams javajson.Value) (int64, error) {
	template, err := s.templateByCode(ctx, templateCode)
	if err != nil {
		return 0, err
	}
	if template == nil {
		return 0, exception.New(enums.MailTemplateNotExists)
	}
	account, err := s.GetMailAccount(ctx, template.AccountID)
	if err != nil {
		return 0, err
	}
	if account == nil {
		return 0, exception.New(enums.MailAccountNotExists)
	}
	if err := validateTemplateParams(template, templateParams); err != nil {
		return 0, err
	}
	var userMail *string
	if userID != nil && userType != nil && lookup != nil {
		if userMail, err = lookup(ctx, *userID, *userType); err != nil {
			return 0, err
		}
	}
	to := newMailSet()
	if userMail != nil {
		to.add(*userMail)
	}
	to.addAll(toMails)
	cc, bcc := newMailSet(), newMailSet()
	cc.addAll(ccMails)
	bcc.addAll(bccMails)
	if len(to.list) == 0 {
		return 0, exception.New(enums.MailSendMailNotExists)
	}
	isSend := template.Status == enums.StatusEnable
	title := formatMailTitle(template.Title, templateParams)
	content := FormatHTML(notify.FormatContent(template.Content, templateParams))
	logID, err := s.createMailLog(ctx, operator, userID, userType, to.list, cc.list, bcc.list, account, template, content,
		templateParams, isSend)
	if err != nil {
		return 0, err
	}
	if isSend {
		message := outgoing{
			logID: logID, accountID: account.ID, nickname: template.Nickname, title: title, content: content,
			to: to.list, cc: cc.list, bcc: bcc.list,
		}
		s.background(ctx, logID, func(sendCtx context.Context) { s.doSendMail(sendCtx, operator, message) })
	}
	return logID, nil
}

// background 在后台执行一次发送：计入 Wait 等待的数量；不随请求取消，停止服务时取消；panic 只记日志（类型与调用栈），
// 不让进程退出（Java 在 MQ 消费线程里，异常不影响服务），邮件日志保持当时的状态。
func (s *Service) background(ctx context.Context, logID int64, send func(context.Context)) {
	s.sending.add()
	go func() {
		defer s.sending.done()
		defer func() {
			if recovered := recover(); recovered != nil {
				slog.Error("后台发送邮件异常", "logId", logID, "panic", fmt.Sprintf("%T", recovered), "stack", string(debug.Stack()))
			}
		}()
		sendCtx, cancel := context.WithCancel(context.WithoutCancel(ctx))
		defer cancel()
		stopCancel := context.AfterFunc(s.stopped, cancel)
		defer stopCancel()
		send(sendCtx)
	}()
}

// mailSet LinkedHashSet<String>：保持首次出现的顺序，只收 Validator.isEmail 合法的地址。
type mailSet struct {
	list []string
	seen map[string]bool
}

func newMailSet() *mailSet {
	return &mailSet{list: []string{}, seen: map[string]bool{}}
}

func (m *mailSet) add(mail string) {
	if isEmail(mail) && !m.seen[mail] {
		m.seen[mail] = true
		m.list = append(m.list, mail)
	}
}

func (m *mailSet) addAll(mails []*string) {
	for _, mail := range mails {
		if mail != nil {
			m.add(*mail)
		}
	}
}

// validateTemplateParams MailSendServiceImpl#validateTemplateParams：模板的每个参数名都要有非 null 的值；templateParams
// 为 null 而模板有参数时 Java 空指针，按系统异常。
func validateTemplateParams(template *model.MailTemplate, templateParams javajson.Value) error {
	keys, err := notify.DecodeParams(template.Params)
	if err != nil {
		return err
	}
	if keys == nil {
		return fmt.Errorf("邮件模板 %d 的 params 为 null", template.ID)
	}
	for _, key := range keys {
		if templateParams.IsNull() {
			return fmt.Errorf("邮件模板 %s 有参数，templateParams 为 null", template.Code)
		}
		if key == nil {
			return exception.New(enums.MailSendTemplateParamMiss, "null")
		}
		if templateParams.Get(*key).IsNull() {
			return exception.New(enums.MailSendTemplateParamMiss, *key)
		}
	}
	return nil
}

// formatMailTitle MailSendServiceImpl#formatMailTitle：替换参数后按 Java 的替换链反转义 HTML 实体（不解析 HTML）。
func formatMailTitle(title string, params javajson.Value) string {
	formatted := notify.FormatContent(title, params)
	if formatted == "" {
		return formatted
	}
	// 依次替换（不是一次性替换）：`&amp;lt;` 先变成 `&lt;` 再变成 `<`，与 Java 的 replace 链相同
	for _, pair := range [][2]string{{"&amp;", "&"}, {"&lt;", "<"}, {"&gt;", ">"}, {"&quot;", `"`}, {"&#39;", "'"}, {"&nbsp;", " "}} {
		formatted = strings.ReplaceAll(formatted, pair[0], pair[1])
	}
	return formatted
}

// createMailLog MailLogServiceImpl#createMailLog：templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报
// template_params 没有默认值；收件人列按逗号连接（StringListTypeHandler）。
func (s *Service) createMailLog(ctx context.Context, operator *int64, userID *int64, userType *int, to, cc, bcc []string,
	account *model.MailAccount, template *model.MailTemplate, content string, templateParams javajson.Value, isSend bool) (int64, error) {
	status := SendStatusIgnore
	if isSend {
		status = SendStatusInit
	}
	toText, ccText, bccText := strings.Join(to, ","), strings.Join(cc, ","), strings.Join(bcc, ",")
	row := &model.MailLog{
		UserID: userID, UserType: userType, ToMails: &toText, CcMails: &ccText, BccMails: &bccText,
		AccountID: account.ID, FromMail: account.Mail, TemplateID: template.ID, TemplateCode: template.Code,
		TemplateNickname: template.Nickname, TemplateTitle: template.Title, TemplateContent: content, SendStatus: status,
	}
	if !templateParams.IsNull() {
		stored := templateParams.JSON()
		row.TemplateParams = &stored
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableMailLog, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// outgoing MailSendMessage：后台发送需要的内容。
type outgoing struct {
	logID       int64
	accountID   int64
	nickname    *string
	title       string
	content     string
	to, cc, bcc []string
}

// smtpAccountOf MailSendServiceImpl#buildMailAccount 加上 Hutool 6.0.0-M22 MailAccount#defaultIfEmpty 的回退：用户名为
// StrUtil.isBlank 时用发件邮箱（实跑：output/go/mail-smtp-probe 的 blank_user），主机为空白时用 `smtp.` 加发件邮箱 `@`
// 之后的部分（源码，未实跑：本机不解析外部域名）。
func smtpAccountOf(account *model.MailAccount) SMTPAccount {
	result := SMTPAccount{
		Host: account.Host, Port: account.Port, Username: account.Username, Password: account.Password,
		SSL: bool(account.SslEnable), StartTLS: bool(account.StarttlsEnable), TimeoutMillis: account.Timeout,
	}
	if hutool.IsBlank(result.Host) {
		result.Host = "smtp." + account.Mail[strings.IndexByte(account.Mail, '@')+1:]
	}
	if hutool.IsBlank(result.Username) {
		result.Username = account.Mail
	}
	return result
}

// doSendMail MailSendServiceImpl#doSendMail：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在 INIT）；发送成功写
// SUCCESS 与 Message-ID，失败写 FAILURE 与固定格式的原因。停止服务取消的发送不写结果，日志保持 INIT。
func (s *Service) doSendMail(ctx context.Context, operator *int64, message outgoing) {
	account, err := s.GetMailAccount(ctx, message.accountID)
	if err == nil && account == nil {
		err = exception.New(enums.MailAccountNotExists)
	}
	if err != nil {
		slog.Error("发送邮件失败：读取邮箱账号失败", "logId", message.logID, "error", err)
		return
	}
	var name string
	if message.nickname != nil && *message.nickname != "" {
		name = *message.nickname
	}
	messageID, sendErr := Send(ctx, s.config.SMTP, smtpAccountOf(account), Envelope{
		FromName: name, From: account.Mail, To: message.to, Cc: message.cc, Bcc: message.bcc, Subject: message.title,
		HTML: message.content, Date: time.Now(),
	})
	if sendErr != nil && ctx.Err() != nil {
		slog.Warn("停止服务，邮件发送中断，日志保持 INIT", "logId", message.logID)
		return
	}
	// 已经发出的邮件照常写结果，不随停止服务取消
	ctx = context.WithoutCancel(ctx)
	values := map[string]any{"send_time": time.Now().In(s.config.Location)}
	if sendErr != nil {
		slog.Warn("发送邮件失败", "logId", message.logID, "error", sendErr)
		values["send_status"] = SendStatusFailure
		values["send_exception"] = sendErr.Error()
	} else {
		values["send_status"] = SendStatusSuccess
		values["send_message_id"] = messageID
	}
	if _, err := db.Updates(logQuery(ctx, s.db).Where("id = ?", message.logID), values, operator); err != nil {
		slog.Error("更新邮件日志失败", "logId", message.logID, "error", err)
	}
}
