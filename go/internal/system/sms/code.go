package sms

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"math/rand/v2"
	"strconv"
	"sync"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// CodeConfig yudao.sms-code.*（SmsCodeProperties）。
type CodeConfig struct {
	ExpireTimes             time.Duration
	SendFrequency           time.Duration
	SendMaximumPerDay       int
	SendMaximumPerIPPerDay  int
	SendMaximumPerIPPerHour int
	ValidateMaximumQuantity int
	BeginCode               int
	EndCode                 int
}

// DefaultCodeConfig Java application.yaml 与 SmsCodeProperties 的默认值；验证码范围为 6 位随机数（Java 的 application.yaml
// 为方便测试固定成 9999，见 go/AGENTS.md 第 13 节）。
func DefaultCodeConfig() CodeConfig {
	return CodeConfig{
		ExpireTimes: 10 * time.Minute, SendFrequency: time.Minute, SendMaximumPerDay: 10,
		SendMaximumPerIPPerDay: 20, SendMaximumPerIPPerHour: 10, ValidateMaximumQuantity: 5,
		BeginCode: 100000, EndCode: 999999,
	}
}

// MaxEndCode 验证码上限：system_sms_code.code 在 MySQL 与 PostgreSQL 都是 varchar(6)。
const MaxEndCode = 999999

// Validate 验证码范围能否生成并写入：0 ≤ BeginCode ≤ EndCode ≤ MaxEndCode（Java 不校验，begin 大于 end 时发送报
// IllegalArgumentException，超过 6 位时写库失败）。
func (c CodeConfig) Validate() error {
	switch {
	case c.BeginCode < 0 || c.EndCode < 0:
		return errors.New("验证码范围不能为负数")
	case c.BeginCode > c.EndCode:
		return errors.New("验证码范围的起始值不能大于结束值")
	case c.EndCode > MaxEndCode:
		return fmt.Errorf("验证码范围的结束值不能超过 %d（验证码列宽 6）", MaxEndCode)
	}
	return nil
}

// Redis 键（RedisKeyConstants）。
const (
	keyValidateCount   = "sms_code_validate_count:%d"
	keySendIPCount     = "sms_code_send_ip_count:%s:%s"
	keySendIPHourCount = "sms_code_send_ip_hour_count:%s:%s"
)

// sendLockName 同一手机号签发的数据库命名锁（Go 增加，见 createSmsCode）。
const sendLockName = "sms_code_send:%s"

// reserveScript、releaseScript SmsCodeRedisDAO 的两段 Lua 脚本（原样）。
var (
	reserveScript = goredis.NewScript("local count = redis.call('INCR', KEYS[1])\n" +
		"if count == 1 then\n" +
		"    redis.call('EXPIRE', KEYS[1], ARGV[2])\n" +
		"end\n" +
		"if count > tonumber(ARGV[1]) then\n" +
		"    redis.call('DECR', KEYS[1])\n" +
		"    return 0\n" +
		"end\n" +
		"return 1\n")
	releaseScript = goredis.NewScript("if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n" +
		"    return redis.call('DECR', KEYS[1])\n" +
		"end\n" +
		"return 0\n")
)

func (s *Service) tryReserve(ctx context.Context, key string, limit int, timeout time.Duration) (bool, error) {
	result, err := reserveScript.Run(ctx, s.redis, []string{key}, strconv.Itoa(limit), strconv.FormatInt(int64(timeout/time.Second), 10)).Int64()
	if err != nil {
		return false, err
	}
	return result == 1, nil
}

func (s *Service) release(ctx context.Context, key string) error {
	return releaseScript.Run(ctx, s.redis, []string{key}).Err()
}

func codeQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableSmsCode), model.TableSmsCode)
}

// selectLastByMobile SmsCodeMapper#selectLastByMobile：手机号（与场景）最新的一条。
func selectLastByMobile(ctx context.Context, gdb *gorm.DB, mobile string, scene *int) (*model.SmsCode, error) {
	q := codeQuery(ctx, gdb).Where("mobile = ?", mobile)
	if scene != nil {
		q = q.Where("scene = ?", *scene)
	}
	var rows []model.SmsCode
	if err := q.Order("id DESC").Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// codeTenantID 验证码绑定的租户：须为真实租户（编号大于 0）。忽略租户的上下文没有可绑定的租户，按系统异常拒绝。
func codeTenantID(scope tenant.Scope) (int64, error) {
	id, ok := scope.ID()
	if !ok || id <= 0 {
		return 0, errors.New("短信验证码需要真实租户")
	}
	return id, nil
}

// SendSmsCode SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code，短信日志里遮蔽）。不在
// 事务里：发送失败时验证码记录与 IP 额度保留（同 Java）。验证码绑定 scope 的租户。签发事务提交后的发送经 afterCommit
// 脱离请求取消：客户端此后断开仍发送一次。
func (s *Service) SendSmsCode(ctx context.Context, scope tenant.Scope, operator *int64, mobile string, scene int, ip string) error {
	templateCode, ok := enums.SmsSceneTemplateCodes[int32(scene)]
	if !ok {
		return fmt.Errorf("验证码场景(%d) 查找不到配置", scene)
	}
	tenantID, err := codeTenantID(scope)
	if err != nil {
		return err
	}
	code, err := s.createSmsCode(ctx, operator, tenantID, mobile, scene, ip)
	if err != nil {
		return err
	}
	params, err := json.Parse([]byte(`{"code":`+json.Quote(code)+`}`), 0)
	if err != nil {
		return err
	}
	return s.afterCommit(ctx, templateCode, func(ctx context.Context) error {
		_, err := s.sendSingleSms(ctx, operator, mobile, nil, nil, templateCode, params, codeParam)
		return err
	})
}

// afterCommit 验证码已提交后执行 send（查模板与渠道、写发送日志、启动后台发送）：脱离请求的取消（限时 sendTimeout），
// 经 runBackground 计入 s.sending（停止服务时等待），send 只执行这一次。
//
// send 的结果在互斥锁下交接，只归一方：
//   - 请求尚未取消，或取消时 send 已有结果：返回该结果（模板不存在等校验错误照常返回），由 HTTP 层记录（业务错误进
//     访问日志的结果码，其它错误按系统异常写应用日志与 API 错误日志），这里不另记 WARN；
//   - 请求取消时 send 还没有结果：立即返回 errCommittedCanceled（包装取消原因，HTTP 层的系统异常日志据此可知验证码
//     已提交、短信在后台继续），之后 send 出错只由后台记 WARN。
//
// 提交前的取消由签发事务回滚，不会走到这里。send panic 时 runBackground 记录栈（logId 为 0），交接的结果为
// 「发送验证码短信 panic」。
func (s *Service) afterCommit(ctx context.Context, templateCode string, send func(ctx context.Context) error) error {
	var (
		mu        sync.Mutex
		result    error
		finished  bool // send 已有结果（result 已写入）
		abandoned bool // 请求已按取消返回，send 的错误由后台记录
	)
	done := make(chan struct{})
	s.runBackground(0, func() {
		sendCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), sendTimeout)
		defer cancel()
		err := errors.New("发送验证码短信 panic")
		defer func() {
			mu.Lock()
			result, finished = err, true
			report := abandoned
			mu.Unlock()
			if report && err != nil {
				slog.Warn("[SendSmsCode][请求已取消，验证码短信发送失败]", "templateCode", templateCode, "error", err)
			}
			close(done)
		}()
		err = send(sendCtx)
	})
	select {
	case <-done:
	case <-ctx.Done():
		mu.Lock()
		if !finished {
			abandoned = true
			mu.Unlock()
			return fmt.Errorf("%w: %w", errCommittedCanceled, ctx.Err())
		}
		mu.Unlock()
	}
	mu.Lock()
	defer mu.Unlock()
	return result
}

// errCommittedCanceled 验证码已提交、发送准备尚未结束时请求被取消（客户端断开）。
var errCommittedCanceled = errors.New("验证码已提交，请求已取消，短信在后台继续发送")

// createSmsCode SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户，不因租户绑定
// 放宽），再依次占用 IP 当日与当前小时的额度（小时额度不足时归还当日额度）。
//
// 同一手机号的签发串行：发送间隔与当日条数是「先查最新一条、再插入」，并发签发时 Java 会都通过。查询到插入在持有
// 数据库命名锁的事务里完成，提交后才释放，下一个签发一定看得到这一条；锁正被占用说明同一手机号正在签发，按发送过快
// 处理。
func (s *Service) createSmsCode(ctx context.Context, operator *int64, tenantID int64, mobile string, scene int, ip string) (string, error) {
	var code string
	lockName := fmt.Sprintf(sendLockName, mobile)
	err := db.WithNamedLock(ctx, s.db, lockName, func(tx *gorm.DB) (err error) {
		if err := db.LockOceanBaseRow(tx, lockName, model.TableSmsCode, "mobile", "code", "create_ip", "scene", "today_index", "used"); err != nil {
			return err
		}
		code, err = s.createSmsCodeLocked(ctx, tx, operator, tenantID, mobile, scene, ip)
		return err
	})
	if errors.Is(err, db.ErrLockBusy) {
		return "", exception.New(enums.SmsCodeSendTooFast)
	}
	return code, err
}

// createSmsCodeLocked 持锁事务 tx 内的检查与插入（只用 tx 与 Redis）。
func (s *Service) createSmsCodeLocked(ctx context.Context, tx *gorm.DB, operator *int64, tenantID int64, mobile string, scene int, ip string) (string, error) {
	cfg := s.config.Code
	last, err := selectLastByMobile(ctx, tx, mobile, nil)
	if err != nil {
		return "", err
	}
	lastScene := last
	if last != nil && last.Scene != scene {
		if lastScene, err = selectLastByMobile(ctx, tx, mobile, &scene); err != nil {
			return "", err
		}
	}
	now := s.now()
	if lastScene != nil && now.Sub(lastScene.CreateTime) < cfg.SendFrequency {
		return "", exception.New(enums.SmsCodeSendTooFast)
	}
	lastToday := last != nil && sameDay(last.CreateTime, now)
	if lastToday && last.TodayIndex >= cfg.SendMaximumPerDay {
		return "", exception.New(enums.SmsCodeExceedSendMaximumQuantityPerDay)
	}
	dayKey := fmt.Sprintf(keySendIPCount, now.Format("20060102"), ip)
	reserved, err := s.tryReserve(ctx, dayKey, cfg.SendMaximumPerIPPerDay, 24*time.Hour)
	if err != nil {
		return "", err
	}
	if !reserved {
		return "", exception.New(enums.SmsCodeExceedSendMaximumQuantityPerIPDay)
	}
	hourKey := fmt.Sprintf(keySendIPHourCount, now.Format("2006010215"), ip)
	if reserved, err = s.tryReserve(ctx, hourKey, cfg.SendMaximumPerIPPerHour, time.Hour); err != nil {
		return "", err
	}
	if !reserved {
		if err := s.release(ctx, dayKey); err != nil {
			return "", err
		}
		return "", exception.New(enums.SmsCodeExceedSendMaximumQuantityPerIPHour)
	}
	// String.format("%0" + endCode 的位数 + "d", randomInt(beginCode, endCode + 1))
	width := len(strconv.Itoa(cfg.EndCode))
	code := fmt.Sprintf("%0*d", width, cfg.BeginCode+rand.IntN(cfg.EndCode-cfg.BeginCode+1))
	todayIndex := 1
	if lastToday {
		todayIndex = last.TodayIndex + 1
	}
	row := &model.SmsCode{Mobile: mobile, Code: code, Scene: scene, TodayIndex: todayIndex, CreateIP: ip, Used: 0, TenantID: tenantID}
	if err := db.InsertRow(tx, model.TableSmsCode, row, operator); err != nil {
		return "", err
	}
	return code, nil
}

// sameDay LocalDateTimeUtils.isToday：按服务时区的日期比较。
func sameDay(t, now time.Time) bool {
	y1, m1, d1 := t.In(now.Location()).Date()
	y2, m2, d2 := now.Date()
	return y1 == y2 && m1 == m2 && d1 == d2
}

// UseSmsCode SmsCodeServiceImpl#useSmsCode：校验后按「未使用」条件认领，并发认领时只有一个成功、其余报已使用。
// tx 为调用方的事务（Java 找回密码的 @Transactional），nil 时直接执行。认领条件同时带手机号、场景与签发租户，
// 校验与认领之间行的身份不变。
func (s *Service) UseSmsCode(ctx context.Context, tx *gorm.DB, scope tenant.Scope, operator *int64, mobile, code string, scene int, usedIP string) error {
	if tx == nil {
		tx = s.db
	}
	tenantID, err := codeTenantID(scope)
	if err != nil {
		return err
	}
	last, err := s.validateSmsCode(ctx, tx, tenantID, mobile, code, scene)
	if err != nil {
		return err
	}
	values := map[string]any{"used": 1, "used_time": s.now(), "used_ip": usedIP}
	claim := codeQuery(ctx, tx).Where("id = ? AND used = ? AND tenant_id = ? AND mobile = ? AND scene = ?", last.ID, 0, tenantID, mobile, scene)
	updated, err := db.Updates(claim, values, operator)
	if err != nil {
		return err
	}
	if updated == 0 {
		return exception.New(enums.SmsCodeUsed)
	}
	return nil
}

// validateSmsCode SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条（跨租户取，新签发的使其它租户
// 之前的失效，同 Java）；签发租户不一致时报不存在，先于过期、已使用与错误次数（其它租户看不到它的状态，也不会耗尽
// 它的错误次数），租户为 0 的旧行（Java 写入）在任何租户都不通过；再先过期、已使用，然后预占一次校验次数（达到上限
// 报 1_002_014_006），验证码不对时保留这次次数、对时归还。
func (s *Service) validateSmsCode(ctx context.Context, tx *gorm.DB, tenantID int64, mobile, code string, scene int) (*model.SmsCode, error) {
	cfg := s.config.Code
	last, err := selectLastByMobile(ctx, tx, mobile, &scene)
	if err != nil {
		return nil, err
	}
	if last == nil || last.TenantID != tenantID {
		return nil, exception.New(enums.SmsCodeNotFound)
	}
	if s.now().Sub(last.CreateTime) >= cfg.ExpireTimes {
		return nil, exception.New(enums.SmsCodeExpired)
	}
	if last.Used == 1 {
		return nil, exception.New(enums.SmsCodeUsed)
	}
	key := fmt.Sprintf(keyValidateCount, last.ID)
	reserved, err := s.tryReserve(ctx, key, cfg.ValidateMaximumQuantity, cfg.ExpireTimes)
	if err != nil {
		return nil, err
	}
	if !reserved {
		return nil, exception.New(enums.SmsCodeExceedValidateMaximumQuantity)
	}
	if last.Code != code {
		return nil, exception.New(enums.SmsCodeNotFound)
	}
	if err := s.release(ctx, key); err != nil {
		return nil, err
	}
	return last, nil
}
