// Package token 访问令牌与刷新令牌，对应 Java OAuth2TokenServiceImpl、OAuth2AccessTokenMapper、
// OAuth2RefreshTokenMapper、OAuth2AccessTokenRedisDAO。
//
// 令牌校验以数据库为准（每次查库）；Redis 的 `oauth2_access_token:{token}` 只按 Java 格式写入和删除，供同库运行的
// Java 实例读取，吊销提交后立即生效。
//
// 租户语义（与 Rust 评审收敛的结果一致，见 rust/AGENTS.md 第 9 节）：
//   - 按令牌值识别（鉴权、刷新时查找刷新令牌）是全局查询，识别出的令牌归属由安全守卫与请求租户比对（不一致 403）。
//   - 刷新、登出只在令牌所属租户与请求租户一致时进行：刷新报 400「无效的刷新令牌」，登出什么都不做。
//   - 锁序统一为「用户行 → 刷新令牌行 → 访问令牌行」：签发先 FOR SHARE 锁用户行并复核启用，刷新再 FOR UPDATE
//     锁刷新令牌行；登出先锁刷新令牌行，再加锁读取并删除该组访问令牌。
//   - 提交后的 Redis 写入、删除是可恢复的副作用：失败只记日志，不把已提交的结果报成失败。
package token

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"
	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/oauth2/client"
	"yudao-server-family/go/internal/system/user"
)

const redisKeyPrefix = "oauth2_access_token:"

var (
	errInvalidRefreshToken = exception.Of(exception.BadRequest.Code, "无效的刷新令牌")
	errRefreshClient       = exception.Of(exception.BadRequest.Code, "刷新令牌的客户端编号不正确")
	errRefreshExpired      = exception.Of(exception.Unauthorized.Code, "刷新令牌已过期")
	errAccessNotFound      = exception.Of(exception.Unauthorized.Code, "访问令牌不存在")
	errAccessExpired       = exception.Of(exception.Unauthorized.Code, "访问令牌已过期")
)

// Service 令牌服务。
type Service struct {
	db      *gorm.DB
	redis   *goredis.Client
	users   *user.Service
	clients *client.Service
	repo    repo
}

// NewService 构造令牌服务。
func NewService(gdb *gorm.DB, redis *goredis.Client, users *user.Service, clients *client.Service) *Service {
	return &Service{db: gdb, redis: redis, users: users, clients: clients}
}

// generateToken IdUtil.fastSimpleUUID()：随机 UUID 去掉横线，32 位小写十六进制。
func generateToken() string {
	return strings.ReplaceAll(uuid.NewString(), "-", "")
}

func isExpired(t time.Time) bool {
	return time.Now().After(t)
}

// buildUserInfo Java buildUserInfo：管理员为 {nickname, deptId}，其它用户类型为空对象。
func (s *Service) buildUserInfo(ctx context.Context, tx *gorm.DB, tenantID, userID int64, userType int) (string, error) {
	if userID <= 0 || userType != commonenums.UserTypeAdmin {
		return "{}", nil
	}
	found, err := s.users.GetUser(ctx, tx, tenant.Of(tenantID), userID)
	if err != nil {
		return "", err
	}
	if found == nil {
		return "", errors.New("构建令牌用户信息时用户不存在")
	}
	var deptID *string
	if found.DeptID != nil {
		text := strconv.FormatInt(*found.DeptID, 10)
		deptID = &text
	}
	info, err := web.Marshal(struct {
		Nickname string  `json:"nickname"`
		DeptID   *string `json:"deptId"`
	}{found.Nickname, deptID})
	return string(info), err
}

// lockActiveUser 签发前在事务里锁住用户行并复核状态（只对管理员）；用户已删除或停用时返回 false。
func (s *Service) lockActiveUser(ctx context.Context, tx *gorm.DB, scope tenant.Scope, userID int64, userType int) (bool, error) {
	if userType != commonenums.UserTypeAdmin {
		return true, nil
	}
	found, err := s.users.LockForToken(ctx, tx, scope, userID)
	if err != nil {
		return false, err
	}
	return found != nil && found.Status == commonenums.StatusEnable, nil
}

// CreateAccessToken Java createAccessToken：同一事务内先插入刷新令牌再插入访问令牌，提交后写 Redis。
// 事务内锁住用户行复核状态，与并发的禁用、删除串行；此时用户已被禁用则返回「登录失败，账号被禁用」。
// operator 为本次请求带的有效令牌对应的用户，写入两条令牌的 creator、updater；匿名请求为 nil。
func (s *Service) CreateAccessToken(ctx context.Context, scope tenant.Scope, userID int64, userType int, clientID string, operator *int64) (*model.OAuth2AccessToken, error) {
	oauthClient, err := s.clients.ValidOAuthClient(ctx, clientID)
	if err != nil {
		return nil, err
	}
	tenantID, err := scope.InsertID()
	if err != nil {
		return nil, err
	}
	var created *model.OAuth2AccessToken
	err = s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		active, err := s.lockActiveUser(ctx, tx, scope, userID, userType)
		if err != nil {
			return err
		}
		if !active {
			return exception.New(enums.AuthLoginUserDisabled)
		}
		now := time.Now()
		refresh := &model.OAuth2RefreshToken{
			UserID:       userID,
			RefreshToken: generateToken(),
			UserType:     userType,
			ClientID:     oauthClient.ClientID,
			ExpiresTime:  now.Add(time.Duration(oauthClient.RefreshTokenValiditySeconds) * time.Second),
			CreateTime:   now,
			UpdateTime:   now,
			TenantID:     tenantID,
		}
		if err := s.repo.insertRefreshToken(ctx, tx, refresh, operator); err != nil {
			return err
		}
		created, err = s.insertAccessToken(ctx, tx, refresh, oauthClient, operator)
		return err
	})
	if err != nil {
		return nil, err
	}
	s.cacheAccessToken(created)
	return created, nil
}

func (s *Service) insertAccessToken(ctx context.Context, tx *gorm.DB, refresh *model.OAuth2RefreshToken, oauthClient *model.OAuth2Client, operator *int64) (*model.OAuth2AccessToken, error) {
	info, err := s.buildUserInfo(ctx, tx, refresh.TenantID, refresh.UserID, refresh.UserType)
	if err != nil {
		return nil, err
	}
	now := time.Now()
	access := &model.OAuth2AccessToken{
		UserID:       refresh.UserID,
		UserType:     refresh.UserType,
		UserInfo:     info,
		AccessToken:  generateToken(),
		RefreshToken: refresh.RefreshToken,
		ClientID:     oauthClient.ClientID,
		Scopes:       refresh.Scopes,
		ExpiresTime:  now.Add(time.Duration(oauthClient.AccessTokenValiditySeconds) * time.Second),
		CreateTime:   now,
		UpdateTime:   now,
		TenantID:     refresh.TenantID,
	}
	if err := s.repo.insertAccessToken(ctx, tx, access, operator); err != nil {
		return nil, err
	}
	return access, nil
}

// owned 令牌所属租户与请求租户一致时，返回令牌所属租户的作用域。
func owned(request tenant.Scope, tokenTenantID int64) (tenant.Scope, bool) {
	id, ok := request.ID()
	if !ok || id != tokenTenantID {
		return tenant.Scope{}, false
	}
	return tenant.Of(tokenTenantID), true
}

// RefreshAccessToken Java refreshAccessToken：不轮换刷新令牌、不删旧访问令牌；过期时删除该组令牌并返回 401。
//
// 只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE 返回系统异常；家族统一返回「无效的刷新令牌」）。
// 签发在事务里锁住用户行与刷新令牌行：刷新令牌已被吊销、用户已停用或删除时同样返回「无效的刷新令牌」。
// operator 同 CreateAccessToken，写入新访问令牌的 creator、updater。
func (s *Service) RefreshAccessToken(ctx context.Context, scope tenant.Scope, refreshToken, clientID string, operator *int64) (*model.OAuth2AccessToken, error) {
	found, err := s.repo.selectRefreshToken(ctx, s.db, globalLookup, refreshToken, false)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, errInvalidRefreshToken
	}
	ownedScope, ok := owned(scope, found.TenantID)
	if !ok {
		slog.Warn("刷新令牌不属于请求租户", "tokenTenant", found.TenantID, "requestTenant", scope.String())
		return nil, errInvalidRefreshToken
	}
	oauthClient, err := s.clients.ValidOAuthClient(ctx, clientID)
	if err != nil {
		return nil, err
	}
	if clientID != found.ClientID {
		return nil, errRefreshClient
	}
	var created *model.OAuth2AccessToken
	var removed []string
	expired := false
	err = s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// 锁顺序与吊销一致：先用户行，再刷新令牌；过期与用户状态都按锁住后的当前行判断
		active, err := s.lockActiveUser(ctx, tx, ownedScope, found.UserID, found.UserType)
		if err != nil {
			return err
		}
		locked, err := s.repo.selectRefreshToken(ctx, tx, ownedScope, refreshToken, true)
		if err != nil {
			return err
		}
		if locked == nil {
			return errInvalidRefreshToken
		}
		if isExpired(locked.ExpiresTime) {
			// Java 先判过期：删除该组令牌并提交，再返回 401（与用户是否停用无关）
			tokens, err := s.removeAccessTokensByRefreshToken(ctx, tx, ownedScope, refreshToken, nil, operator)
			if err != nil {
				return err
			}
			removed = tokens
			deleted, err := s.repo.deleteRefreshTokenByID(ctx, tx, ownedScope, locked.ID, operator)
			if err != nil {
				return err
			}
			if deleted {
				removed = append(removed, refreshToken)
			}
			expired = true
			return nil
		}
		if !active {
			return errInvalidRefreshToken
		}
		created, err = s.insertAccessToken(ctx, tx, locked, oauthClient, operator)
		return err
	})
	if err != nil {
		return nil, err
	}
	if expired {
		s.uncache(removed)
		return nil, errRefreshExpired
	}
	s.cacheAccessToken(created)
	return created, nil
}

// CheckAccessToken Java checkAccessToken：全局识别；访问令牌查不到时再按刷新令牌查（Java getAccessToken，
// WebSocket 等只能带一个令牌的场景）。令牌不存在或过期时返回 401 业务错误。
func (s *Service) CheckAccessToken(ctx context.Context, token string) (*security.LoginUser, error) {
	found, err := s.repo.selectAccessToken(ctx, s.db, globalLookup, token)
	if err != nil {
		return nil, err
	}
	if found == nil {
		refresh, err := s.repo.selectRefreshToken(ctx, s.db, globalLookup, token, false)
		if err != nil {
			return nil, err
		}
		if refresh != nil && !isExpired(refresh.ExpiresTime) {
			info, err := s.buildUserInfo(ctx, s.db, refresh.TenantID, refresh.UserID, refresh.UserType)
			if err != nil {
				return nil, err
			}
			found = &model.OAuth2AccessToken{
				ID: refresh.ID, UserID: refresh.UserID, UserType: refresh.UserType, UserInfo: info,
				AccessToken: refresh.RefreshToken, RefreshToken: refresh.RefreshToken, ClientID: refresh.ClientID,
				Scopes: refresh.Scopes, ExpiresTime: refresh.ExpiresTime, TenantID: refresh.TenantID,
			}
		}
	}
	if found == nil {
		return nil, errAccessNotFound
	}
	if isExpired(found.ExpiresTime) {
		return nil, errAccessExpired
	}
	return loginUserOf(found), nil
}

func loginUserOf(token *model.OAuth2AccessToken) *security.LoginUser {
	info := map[string]string{}
	var raw map[string]*string
	if json.Unmarshal([]byte(token.UserInfo), &raw) == nil {
		for key, value := range raw {
			if value != nil {
				info[key] = *value
			}
		}
	}
	var scopes []string
	if token.Scopes != nil {
		_ = json.Unmarshal([]byte(*token.Scopes), &scopes)
	}
	return &security.LoginUser{
		ID: token.UserID, UserType: token.UserType, TenantID: token.TenantID,
		Scopes: scopes, ExpiresTime: token.ExpiresTime, Info: info,
	}
}

// removeAccessTokensByRefreshToken 删除同一刷新令牌下的访问令牌（租户内），返回实际被本次删除的访问令牌值。
// 锁序：先锁刷新令牌行，等并发的刷新签发提交并挡住之后的签发；再加锁读取该组访问令牌。
// operator 写入被删访问令牌的 updater（deleteById 填充），匿名为 NULL。
func (s *Service) removeAccessTokensByRefreshToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, refreshToken string, current *model.OAuth2AccessToken, operator *int64) ([]string, error) {
	if _, err := s.repo.selectRefreshToken(ctx, tx, scope, refreshToken, true); err != nil {
		return nil, err
	}
	tokens, err := s.repo.selectAccessTokensByRefreshTokenForUpdate(ctx, tx, scope, refreshToken)
	if err != nil {
		return nil, err
	}
	if current != nil {
		present := false
		for _, item := range tokens {
			present = present || item.ID == current.ID
		}
		if !present {
			tokens = append(tokens, *current)
		}
	}
	var removed []string
	for _, item := range tokens {
		deleted, err := s.repo.deleteAccessTokenByID(ctx, tx, scope, item.ID, operator)
		if err != nil {
			return nil, err
		}
		if deleted {
			removed = append(removed, item.AccessToken)
		}
	}
	return removed, nil
}

// errNothingRemoved 登出时本次没有删除任何行，回滚空事务。
var errNothingRemoved = errors.New("nothing removed")

// RemoveAccessToken Java removeAccessToken：删除同一刷新令牌下的全部访问令牌和刷新令牌。
// 只处理属于请求租户的令牌；令牌不存在、不属于请求租户或已被并发删除时返回 nil，调用方不记登出日志、不清缓存。
// operator 为本次请求的登录用户，写入被删访问令牌的 updater；刷新令牌按条件删除，不填充。
func (s *Service) RemoveAccessToken(ctx context.Context, scope tenant.Scope, accessToken string, operator *int64) (*model.OAuth2AccessToken, error) {
	found, err := s.repo.selectAccessToken(ctx, s.db, globalLookup, accessToken)
	if err != nil || found == nil {
		return nil, err
	}
	ownedScope, ok := owned(scope, found.TenantID)
	if !ok {
		slog.Warn("退出的令牌不属于请求租户，忽略", "tokenTenant", found.TenantID, "requestTenant", scope.String())
		return nil, nil
	}
	var removed []string
	err = s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		tokens, err := s.removeAccessTokensByRefreshToken(ctx, tx, ownedScope, found.RefreshToken, found, operator)
		if err != nil {
			return err
		}
		refreshDeleted, err := s.repo.deleteRefreshToken(ctx, tx, ownedScope, found.RefreshToken)
		if err != nil {
			return err
		}
		if len(tokens) == 0 && !refreshDeleted {
			return errNothingRemoved
		}
		removed = append(tokens, found.RefreshToken)
		return nil
	})
	if errors.Is(err, errNothingRemoved) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	s.uncache(removed)
	return found, nil
}

// redisAccessToken 写入 Redis 的结构，对应 Java JsonUtils.toJsonString(OAuth2AccessTokenDO)（审计字段置空）。
type redisAccessToken struct {
	ID           web.Long        `json:"id"`
	AccessToken  string          `json:"accessToken"`
	RefreshToken string          `json:"refreshToken"`
	UserID       web.Long        `json:"userId"`
	UserType     int             `json:"userType"`
	UserInfo     json.RawMessage `json:"userInfo"`
	ClientID     string          `json:"clientId"`
	Scopes       json.RawMessage `json:"scopes"`
	ExpiresTime  web.Time        `json:"expiresTime"`
	TenantID     web.Long        `json:"tenantId"`
	CreateTime   *web.Time       `json:"createTime"`
	UpdateTime   *web.Time       `json:"updateTime"`
	Creator      *string         `json:"creator"`
	Updater      *string         `json:"updater"`
	Deleted      *bool           `json:"deleted"`
}

// cacheAccessToken 提交后写 Redis 缓存。失败只记日志；写入后按令牌所属租户复核令牌行仍在，
// 已被并发撤销或复核失败时删掉刚写的缓存（鉴权仍以数据库为准，只损失缓存）。
func (s *Service) cacheAccessToken(token *model.OAuth2AccessToken) {
	ctx := context.Background()
	ttl := time.Until(token.ExpiresTime).Truncate(time.Second)
	if ttl <= 0 {
		return
	}
	scopes := json.RawMessage("null")
	if token.Scopes != nil && json.Valid([]byte(*token.Scopes)) {
		scopes = json.RawMessage(*token.Scopes)
	}
	userInfo := json.RawMessage("null")
	if json.Valid([]byte(token.UserInfo)) {
		userInfo = json.RawMessage(token.UserInfo)
	}
	value, err := web.Marshal(redisAccessToken{
		ID: web.Long(token.ID), AccessToken: token.AccessToken, RefreshToken: token.RefreshToken,
		UserID: web.Long(token.UserID), UserType: token.UserType, UserInfo: userInfo, ClientID: token.ClientID,
		Scopes: scopes, ExpiresTime: web.Time(token.ExpiresTime), TenantID: web.Long(token.TenantID),
	})
	if err == nil {
		err = s.redis.Set(ctx, redisKeyPrefix+token.AccessToken, value, ttl).Err()
	}
	if err != nil {
		slog.Warn("写入访问令牌缓存失败，令牌已生效", "userId", token.UserID, "error", err)
		return
	}
	alive, err := s.repo.existsAccessToken(ctx, s.db, tenant.Of(token.TenantID), token.ID)
	if err != nil {
		slog.Warn("复核访问令牌失败，删除刚写入的缓存", "userId", token.UserID, "error", err)
	}
	if err != nil || !alive {
		s.uncache([]string{token.AccessToken})
	}
}

// uncache 提交后删除 Redis 缓存，失败只记日志。
func (s *Service) uncache(tokens []string) {
	if len(tokens) == 0 {
		return
	}
	keys := make([]string, 0, len(tokens))
	for _, token := range tokens {
		keys = append(keys, redisKeyPrefix+token)
	}
	if err := s.redis.Del(context.Background(), keys...).Err(); err != nil {
		slog.Error("清理访问令牌缓存失败", "count", len(keys), "error", err)
	}
}
