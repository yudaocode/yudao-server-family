package sms

import (
	"context"
	crand "crypto/rand"
	"errors"
	"fmt"
	"log/slog"
	"math/rand/v2"
	"strconv"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/javajson"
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

// Redis 键（RedisKeyConstants）。keySendLock 是 Go 增加的签发锁。
const (
	keyValidateCount   = "sms_code_validate_count:%d"
	keySendIPCount     = "sms_code_send_ip_count:%s:%s"
	keySendIPHourCount = "sms_code_send_ip_hour_count:%s:%s"
	keySendLock        = "sms_code_send_lock:%s"
)

// sendLockTTL 签发锁的有效期：远小于发送间隔（默认 1 分钟），进程中途退出时最多影响这段时间。
const sendLockTTL = 10 * time.Second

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
	// unlockScript 只删除自己持有的签发锁。
	unlockScript = goredis.NewScript("if redis.call('GET', KEYS[1]) == ARGV[1] then\n" +
		"    return redis.call('DEL', KEYS[1])\n" +
		"end\n" +
		"return 0\n")
)

// lockMobile 同一手机号的签发串行：发送间隔与当日条数是「先查最新一条、再插入」，并发签发时 Java 会都通过。
// 没拿到锁说明同一手机号正在签发，按发送过快处理。
func (s *Service) lockMobile(ctx context.Context, mobile string) (unlock func(), locked bool, err error) {
	key, token := fmt.Sprintf(keySendLock, mobile), crand.Text()
	if locked, err = s.redis.SetNX(ctx, key, token, sendLockTTL).Result(); err != nil || !locked {
		return nil, false, err
	}
	return func() {
		if err := unlockScript.Run(context.WithoutCancel(ctx), s.redis, []string{key}, token).Err(); err != nil {
			slog.Warn("[createSmsCode][释放签发锁失败]", "error", err)
		}
	}, true, nil
}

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
// 事务里：发送失败时验证码记录与 IP 额度保留（同 Java）。验证码绑定 scope 的租户。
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
	params, err := javajson.Parse([]byte(`{"code":`+javajson.Quote(code)+`}`), 0)
	if err != nil {
		return err
	}
	_, err = s.sendSingleSms(ctx, operator, mobile, nil, nil, templateCode, params, codeParam)
	return err
}

// createSmsCode SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户，不因租户绑定
// 放宽），再依次占用 IP 当日与当前小时的额度（小时额度不足时归还当日额度）。同一手机号的签发串行（lockMobile）。
func (s *Service) createSmsCode(ctx context.Context, operator *int64, tenantID int64, mobile string, scene int, ip string) (string, error) {
	cfg := s.config.Code
	unlock, locked, err := s.lockMobile(ctx, mobile)
	if err != nil {
		return "", err
	}
	if !locked {
		return "", exception.New(enums.SmsCodeSendTooFast)
	}
	defer unlock()
	last, err := selectLastByMobile(ctx, s.db, mobile, nil)
	if err != nil {
		return "", err
	}
	lastScene := last
	if last != nil && last.Scene != scene {
		if lastScene, err = selectLastByMobile(ctx, s.db, mobile, &scene); err != nil {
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
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableSmsCode, row, operator); err != nil {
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
