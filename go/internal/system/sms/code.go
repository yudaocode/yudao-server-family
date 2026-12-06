package sms

import (
	"context"
	"fmt"
	"math/rand/v2"
	"strconv"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/javajson"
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

// Redis 键（RedisKeyConstants）。
const (
	keyValidateCount   = "sms_code_validate_count:%d"
	keySendIPCount     = "sms_code_send_ip_count:%s:%s"
	keySendIPHourCount = "sms_code_send_ip_hour_count:%s:%s"
)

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

// SendSmsCode SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code）。不在事务里：发送失败时
// 验证码记录与 IP 额度保留（同 Java）。
func (s *Service) SendSmsCode(ctx context.Context, operator *int64, mobile string, scene int, ip string) error {
	templateCode, ok := enums.SmsSceneTemplateCodes[int32(scene)]
	if !ok {
		return fmt.Errorf("验证码场景(%d) 查找不到配置", scene)
	}
	code, err := s.createSmsCode(ctx, operator, mobile, scene, ip)
	if err != nil {
		return err
	}
	params, err := javajson.Parse([]byte(`{"code":`+javajson.Quote(code)+`}`), 0)
	if err != nil {
		return err
	}
	_, err = s.SendSingleSms(ctx, operator, mobile, nil, nil, templateCode, params)
	return err
}

// createSmsCode SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号，再依次占用 IP 当日与
// 当前小时的额度（小时额度不足时归还当日额度）。
func (s *Service) createSmsCode(ctx context.Context, operator *int64, mobile string, scene int, ip string) (string, error) {
	cfg := s.config.Code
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
	row := &model.SmsCode{Mobile: mobile, Code: code, Scene: scene, TodayIndex: todayIndex, CreateIP: ip, Used: 0}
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
// tx 为调用方的事务（Java 找回密码的 @Transactional），nil 时直接执行。
func (s *Service) UseSmsCode(ctx context.Context, tx *gorm.DB, operator *int64, mobile, code string, scene int, usedIP string) error {
	if tx == nil {
		tx = s.db
	}
	last, err := s.validateSmsCode(ctx, tx, mobile, code, scene)
	if err != nil {
		return err
	}
	values := map[string]any{"used": 1, "used_time": s.now(), "used_ip": usedIP}
	updated, err := db.Updates(codeQuery(ctx, tx).Where("id = ? AND used = ?", last.ID, 0), values, operator)
	if err != nil {
		return err
	}
	if updated == 0 {
		return exception.New(enums.SmsCodeUsed)
	}
	return nil
}

// validateSmsCode SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条；先过期、已使用，再预占一次校验
// 次数（达到上限报 1_002_014_006），验证码不对时保留这次次数、对时归还。
func (s *Service) validateSmsCode(ctx context.Context, tx *gorm.DB, mobile, code string, scene int) (*model.SmsCode, error) {
	cfg := s.config.Code
	last, err := selectLastByMobile(ctx, tx, mobile, &scene)
	if err != nil {
		return nil, err
	}
	if last == nil {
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
