package auth

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	goredis "github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
)

func init() {
	web.RegisterPattern("auth_qrcode", `^[a-f0-9]{32}$`)
}

const (
	// qrcodePrefix AdminAuthQrcodeServiceImpl.QRCODE_PREFIX：手机端识别登录二维码的前缀，不含领取凭证。
	qrcodePrefix = "YuDaoLogin:"
	// qrcodeExpire AdminAuthQrcodeRedisDAO.EXPIRE_TIME。
	qrcodeExpire = 180 * time.Second
)

// 三段 Lua 与 AdminAuthQrcodeRedisDAO 逐字相同：一个 Hash 保存状态、用户编号和领取凭证摘要。
var (
	// qrcodeCreateScript 创建等待确认的二维码并原子设置过期时间；已有编号不覆盖。ARGV：等待状态、凭证摘要、有效秒数。
	qrcodeCreateScript = goredis.NewScript(`
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
`)
	// qrcodeConfirmScript 等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新 TTL。
	// ARGV：用户编号、等待状态、确认状态。
	qrcodeConfirmScript = goredis.NewScript(`
local status = redis.call('HGET', KEYS[1], 'status')
if not status then return nil end
if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end
if status ~= ARGV[2] then return nil end
redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])
return ARGV[1]
`)
	// qrcodePollScript 校验领取凭证，返回状态和用户；已确认时原子删除，只能领取一次。ARGV：凭证摘要、等待状态、确认状态。
	qrcodePollScript = goredis.NewScript(`
if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end
local status = redis.call('HGET', KEYS[1], 'status')
if status == ARGV[2] then return {status} end
if status ~= ARGV[3] then return {} end
local userId = redis.call('HGET', KEYS[1], 'userId')
if not userId then return {} end
redis.call('DEL', KEYS[1])
return {status, userId}
`)
)

// QrcodeStore AdminAuthQrcodeRedisDAO：扫码登录二维码的 Redis 存取。
type QrcodeStore struct {
	redis *goredis.Client
}

// NewQrcodeStore 构造扫码登录的 Redis 存取。
func NewQrcodeStore(client *goredis.Client) *QrcodeStore {
	return &QrcodeStore{redis: client}
}

// SetQrcodeStore 装配扫码登录的 Redis 存取。
func (s *Service) SetQrcodeStore(store *QrcodeStore) {
	s.qrcodes = store
}

// qrcodeKey RedisKeyConstants.AUTH_QRCODE（auth_qrcode:{qrcodeId}），有租户上下文时追加 :{tenantId}。
func qrcodeKey(scope tenant.Scope, qrcodeID string) string {
	key := "auth_qrcode:" + qrcodeID
	if tenantID, ok := scope.ID(); ok {
		key += ":" + strconv.FormatInt(tenantID, 10)
	}
	return key
}

// sha256Hex hutool DigestUtil#sha256Hex（UTF-8，小写十六进制）。
func sha256Hex(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

// simpleUUID hutool IdUtil#simpleUUID：随机 UUID 去掉连字符，32 位小写十六进制。
func simpleUUID() string {
	return strings.ReplaceAll(uuid.NewString(), "-", "")
}

func (q *QrcodeStore) create(ctx context.Context, scope tenant.Scope, qrcodeID, secretHash string) error {
	created, err := qrcodeCreateScript.Run(ctx, q.redis, []string{qrcodeKey(scope, qrcodeID)},
		strconv.Itoa(enums.AuthQrcodeStatusWaiting), secretHash, strconv.Itoa(int(qrcodeExpire/time.Second))).Int64()
	if err != nil {
		return err
	}
	if created != 1 {
		return exception.New(enums.AuthQrcodeInvalid)
	}
	return nil
}

func (q *QrcodeStore) confirm(ctx context.Context, scope tenant.Scope, qrcodeID string, userID int64) error {
	user := strconv.FormatInt(userID, 10)
	confirmed, err := qrcodeConfirmScript.Run(ctx, q.redis, []string{qrcodeKey(scope, qrcodeID)},
		user, strconv.Itoa(enums.AuthQrcodeStatusWaiting), strconv.Itoa(enums.AuthQrcodeStatusConfirmed)).Text()
	if errors.Is(err, goredis.Nil) {
		// 二维码过期或已被领取
		return exception.New(enums.AuthQrcodeInvalid)
	}
	if err != nil {
		return err
	}
	if confirmed != user {
		return exception.New(enums.AuthQrcodeAlreadyConfirmed)
	}
	return nil
}

// poll 返回状态与（确认时的）用户编号。
func (q *QrcodeStore) poll(ctx context.Context, scope tenant.Scope, qrcodeID, secretHash string) (int, int64, error) {
	result, err := qrcodePollScript.Run(ctx, q.redis, []string{qrcodeKey(scope, qrcodeID)},
		secretHash, strconv.Itoa(enums.AuthQrcodeStatusWaiting), strconv.Itoa(enums.AuthQrcodeStatusConfirmed)).StringSlice()
	if err != nil {
		return 0, 0, err
	}
	// 二维码过期、已领取或凭证不正确时为空列表
	if len(result) == 0 {
		return 0, 0, exception.New(enums.AuthQrcodeInvalid)
	}
	if result[0] == strconv.Itoa(enums.AuthQrcodeStatusWaiting) {
		return enums.AuthQrcodeStatusWaiting, 0, nil
	}
	if len(result) < 2 {
		return 0, 0, fmt.Errorf("扫码登录的领取结果缺少用户编号：%v", result)
	}
	userID, err := strconv.ParseInt(result[1], 10, 64)
	if err != nil {
		return 0, 0, err
	}
	return enums.AuthQrcodeStatusConfirmed, userID, nil
}

// AuthQrcodeConfirmReqVO 管理后台 - 手机确认扫码登录 Request VO。
type AuthQrcodeConfirmReqVO struct {
	QrcodeID *string `json:"qrcodeId" validate:"notempty,auth_qrcode" msg:"notempty=二维码编号不能为空;auth_qrcode=二维码编号格式不正确"`
}

// AuthQrcodePollReqVO 管理后台 - 电脑轮询扫码登录 Request VO（继承 AuthQrcodeConfirmReqVO）。
type AuthQrcodePollReqVO struct {
	QrcodeID *string `json:"qrcodeId" validate:"notempty,auth_qrcode" msg:"notempty=二维码编号不能为空;auth_qrcode=二维码编号格式不正确"`
	Secret   *string `json:"secret" validate:"notempty,auth_qrcode" msg:"notempty=领取凭证不能为空;auth_qrcode=领取凭证格式不正确"`
}

// AuthQrcodeCreateRespVO 管理后台 - 扫码登录二维码 Response VO。
type AuthQrcodeCreateRespVO struct {
	QrcodeID  string `json:"qrcodeId"`
	Secret    string `json:"secret"`
	QrContent string `json:"qrContent"`
	ExpiresIn int    `json:"expiresIn"`
}

// AuthQrcodePollRespVO 管理后台 - 扫码登录结果 Response VO：login 只在确认成功时返回，等待时为 null。
type AuthQrcodePollRespVO struct {
	Status int              `json:"status"`
	Login  *AuthLoginRespVO `json:"login"`
}

// CreateAuthQrcode AdminAuthQrcodeServiceImpl#createAuthQrcode：编号与领取凭证各是一个 simpleUUID，Redis 只存凭证的
// SHA-256 摘要；二维码内容不含凭证。
func (s *Service) CreateAuthQrcode(ctx context.Context, scope tenant.Scope) (*AuthQrcodeCreateRespVO, error) {
	qrcodeID, secret := simpleUUID(), simpleUUID()
	if err := s.qrcodes.create(ctx, scope, qrcodeID, sha256Hex(secret)); err != nil {
		return nil, err
	}
	return &AuthQrcodeCreateRespVO{QrcodeID: qrcodeID, Secret: secret, QrContent: qrcodePrefix + qrcodeID,
		ExpiresIn: int(qrcodeExpire / time.Second)}, nil
}

// ConfirmAuthQrcode AdminAuthQrcodeServiceImpl#confirmAuthQrcode：登录用户确认；过期或已领取报 1_002_000_009，
// 已被别的用户确认报 1_002_000_010，同一用户重复确认照常成功。
func (s *Service) ConfirmAuthQrcode(ctx context.Context, scope tenant.Scope, qrcodeID string, userID int64) error {
	return s.qrcodes.confirm(ctx, scope, qrcodeID, userID)
}

// QrcodeLogin AdminAuthServiceImpl#qrcodeLogin（@DataPermission(enable = false)）：等待确认时只返回状态；已确认时
// 二维码随领取删除，用户不存在报 1_002_003_003，否则记录登录日志（类型 105，账号为用户的账号）并创建令牌。
func (s *Service) QrcodeLogin(ctx context.Context, scope tenant.Scope, client Client, req *AuthQrcodePollReqVO) (*AuthQrcodePollRespVO, error) {
	status, userID, err := s.qrcodes.poll(ctx, scope, *req.QrcodeID, sha256Hex(*req.Secret))
	if err != nil {
		return nil, err
	}
	resp := &AuthQrcodePollRespVO{Status: status}
	if status == enums.AuthQrcodeStatusWaiting {
		return resp, nil
	}
	found, err := s.users.GetUser(ctx, nil, scope, userID)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.UserNotExists)
	}
	resp.Login, err = s.createTokenAfterLoginSuccess(ctx, scope, client, found, found.Username, enums.LoginLogTypeQrcode)
	if err != nil {
		return nil, err
	}
	return resp, nil
}

// createQrcode 生成扫码登录二维码。Java：AuthController#createAuthQrcode，@PermitAll。
func (h *Handler) createQrcode(c *gin.Context) {
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.CreateAuthQrcode(c.Request.Context(), scope)
	web.Respond(c, resp, err)
}

// confirmQrcode 手机确认扫码登录，要求登录。Java：AuthController#confirmAuthQrcode。
func (h *Handler) confirmQrcode(c *gin.Context) {
	var req AuthQrcodeConfirmReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	err = h.service.ConfirmAuthQrcode(c.Request.Context(), scope, *req.QrcodeID, web.LoginUser(c).ID)
	web.Respond(c, true, err)
}

// qrcodeLogin 电脑轮询领取扫码登录结果。Java：AuthController#qrcodeLogin，@PermitAll。
func (h *Handler) qrcodeLogin(c *gin.Context) {
	var req AuthQrcodePollReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.QrcodeLogin(c.Request.Context(), scope, clientOf(c), &req)
	web.Respond(c, resp, err)
}
