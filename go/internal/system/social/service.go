// Package social 社交客户端与社交用户，对应 Java SocialClientServiceImpl（授权与客户端管理）、SocialUserServiceImpl。
// 平台请求在 social/provider（JustAuth 1.16.7 的移植，与 Rust system::social::provider 一致）。
//
// 三张表都继承 BaseDO 而未标 @TenantIgnore，按租户隔离。与 Java 的差异见 go/AGENTS.md「社交登录的差异」：
//   - 凭据只取启用的社交客户端，不合并 yaml 的全局配置；
//   - 每次登录、绑定都校验并一次性消费 state、向平台换码，不按 type + code + state 复用历史社交用户；未绑定的社交登录
//     留一条 10 分钟的接续记录，供随后的账号密码登录绑定；
//   - 不保存、不返回可复用的授权材料（令牌、授权码、state）；
//   - 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户、保存社交用户、替换绑定。
package social

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/google/uuid"
	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/social/provider"
)

// 社交用户各列的最大字符数（system_social_user）。
const (
	nicknameMaxChars = 32
	avatarMaxChars   = 255
)

// 未绑定的社交登录留给「账号密码登录并绑定」的接续记录。
const (
	continuationTTL       = 10 * time.Minute
	continuationKeyPrefix = "social_auth_continuation:"
)

// Service 社交服务。
type Service struct {
	db       *gorm.DB
	redis    *goredis.Client
	platform *provider.Client
}

// NewService 构造社交服务；platform 为 nil 时按生产配置创建（state 存 Redis）。
func NewService(gdb *gorm.DB, redis *goredis.Client, platform *provider.Client) *Service {
	if platform == nil {
		platform = provider.NewClient(provider.Options{Redis: redis})
	}
	return &Service{db: gdb, redis: redis, platform: platform}
}

func authFailure(reason string) error {
	return exception.New(enums.SocialUserAuthFailure, reason)
}

// clip 按字符截断。
func clip(value string, maxChars int) string {
	if utf8.RuneCountInString(value) <= maxChars {
		return value
	}
	count := 0
	for index := range value {
		if count == maxChars {
			return value[:index]
		}
		count++
	}
	return value
}

// selectOne MyBatis-Plus selectOne：多于一行时报错（Java TooManyResultsException，按系统异常处理）。
func selectOne[T any](query *gorm.DB, what string) (*T, error) {
	var rows []T
	if err := query.Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	}
	return nil, fmt.Errorf("%s 有多行", what)
}

// ========== 社交客户端 ==========

func (s *Service) clientQuery(ctx context.Context, tx *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableSocialClient), model.TableSocialClient)
}

// CreateSocialClient SocialClientServiceImpl#createSocialClient：校验同一用户类型、平台只有一个，再按请求照写（含 id）。
func (s *Service) CreateSocialClient(ctx context.Context, ts tenant.Scope, operator *int64, req *SocialClientSaveReqVO) (int64, error) {
	if err := s.validateClientUnique(ctx, ts, nil, int(*req.UserType), int(*req.SocialType)); err != nil {
		return 0, err
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return 0, err
	}
	row := &model.SocialClient{
		Name: *req.Name, SocialType: int(*req.SocialType), UserType: int(*req.UserType), ClientID: *req.ClientID,
		ClientSecret: *req.ClientSecret, AgentID: req.AgentID, PublicKey: req.PublicKey, Status: int(*req.Status), TenantID: tenantID,
	}
	if req.ID != nil {
		row.ID = *req.ID
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableSocialClient, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateSocialClient SocialClientServiceImpl#updateSocialClient：先校验存在（id 为 null 时查不到）与唯一，再只写非 null 的字段。
func (s *Service) UpdateSocialClient(ctx context.Context, ts tenant.Scope, operator *int64, req *SocialClientSaveReqVO) error {
	if req.ID == nil {
		return exception.New(enums.SocialClientNotExists)
	}
	if err := s.validateClientExists(ctx, ts, *req.ID); err != nil {
		return err
	}
	if err := s.validateClientUnique(ctx, ts, req.ID, int(*req.UserType), int(*req.SocialType)); err != nil {
		return err
	}
	values := map[string]any{
		"name": *req.Name, "social_type": *req.SocialType, "user_type": *req.UserType, "client_id": *req.ClientID,
		"client_secret": *req.ClientSecret, "status": *req.Status,
	}
	db.SetIfNotNil(values, "agent_id", req.AgentID)
	db.SetIfNotNil(values, "public_key", req.PublicKey)
	_, err := db.Updates(s.clientQuery(ctx, s.db, ts).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteSocialClient SocialClientServiceImpl#deleteSocialClient：先校验存在，逻辑删除写删除人。
func (s *Service) DeleteSocialClient(ctx context.Context, ts tenant.Scope, id int64, operator *int64) error {
	if err := s.validateClientExists(ctx, ts, id); err != nil {
		return err
	}
	_, err := db.MarkDeletedBy(s.clientQuery(ctx, s.db, ts).Where("id = ?", id), model.TableSocialClient, operator)
	return err
}

// DeleteSocialClientList SocialClientServiceImpl#deleteSocialClientList：deleteByIds，不校验存在。
func (s *Service) DeleteSocialClientList(ctx context.Context, ts tenant.Scope, ids []int64, operator *int64) error {
	_, err := db.MarkDeletedBy(s.clientQuery(ctx, s.db, ts).Where("id IN ?", ids), model.TableSocialClient, operator)
	return err
}

// GetSocialClient SocialClientServiceImpl#getSocialClient。
func (s *Service) GetSocialClient(ctx context.Context, ts tenant.Scope, id int64) (*model.SocialClient, error) {
	var rows []model.SocialClient
	if err := s.clientQuery(ctx, s.db, ts).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// GetSocialClientPage SocialClientMapper#selectPage：name、clientId 模糊，socialType、userType、status 精确，按 id 倒序。
func (s *Service) GetSocialClientPage(ctx context.Context, ts tenant.Scope, req *SocialClientPageReqVO) (web.PageResult[SocialClientRespVO], error) {
	var rows []model.SocialClient
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(s.clientQuery(ctx, s.db, ts), "name", req.Name)
		q = db.EqIfPresent(q, "social_type", req.SocialType)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		q = db.LikeIfPresent(q, "client_id", req.ClientID)
		return db.EqIfPresent(q, "status", req.Status)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[SocialClientRespVO]{}, err
	}
	return web.MapPage(total, rows, ClientRespOf), nil
}

func (s *Service) validateClientExists(ctx context.Context, ts tenant.Scope, id int64) error {
	found, err := s.GetSocialClient(ctx, ts, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.SocialClientNotExists)
	}
	return nil
}

// validateClientUnique SocialClientServiceImpl#validateSocialClientUnique：同租户、同用户类型、同平台已有另一条即报错。
// 库里已有多条时取第一行（Java selectOne 报系统异常，见第 13 节）。
func (s *Service) validateClientUnique(ctx context.Context, ts tenant.Scope, id *int64, userType, socialType int) error {
	var rows []model.SocialClient
	err := s.clientQuery(ctx, s.db, ts).Where("social_type = ? AND user_type = ?", socialType, userType).
		Order("id").Limit(1).Find(&rows).Error
	if err != nil || len(rows) == 0 {
		return err
	}
	if id == nil || rows[0].ID != *id {
		return exception.New(enums.SocialClientUnique)
	}
	return nil
}

// ========== 授权 ==========

// builtRequest 启用的社交客户端构造出的授权请求，带客户端编号与凭据指纹（接续记录按指纹核对）。
type builtRequest struct {
	request     *provider.Request
	clientID    int64
	fingerprint string
}

// clientFingerprint 社交客户端的凭据指纹：数据行编号与应用编号、密钥、agentId、公钥按长度前缀拼接后的 SHA-256。
// 同一数据行原地换了凭据时随之改变，只改名称等其它列时不变；只存摘要，不存凭据本身。
func clientFingerprint(row *model.SocialClient) string {
	hasher := sha256.New()
	deref := func(value *string) string {
		if value == nil {
			return ""
		}
		return *value
	}
	for _, part := range []string{strconv.FormatInt(row.ID, 10), row.ClientID, row.ClientSecret, deref(row.AgentID), deref(row.PublicKey)} {
		var length [8]byte
		binary.BigEndian.PutUint64(length[:], uint64(len(part)))
		hasher.Write(length[:])
		hasher.Write([]byte(part))
	}
	return hex.EncodeToString(hasher.Sum(nil))
}

// buildAuthRequest Java buildAuthRequest：平台 → 本租户该用户类型的社交客户端（selectOne，须启用）→ 构造请求。
// 凭据不完整、回调地址不合法等按授权失败返回。
func (s *Service) buildAuthRequest(ctx context.Context, ts tenant.Scope, socialType int32, userType int, redirectURI *string) (*builtRequest, error) {
	if _, ok := provider.SourceOf(socialType); !ok {
		return nil, authFailure("社交平台未开启")
	}
	found, err := selectOne[model.SocialClient](s.clientQuery(ctx, s.db, ts).
		Where("social_type = ? AND user_type = ?", socialType, userType), "社交客户端")
	if err != nil {
		return nil, err
	}
	if found == nil || found.Status != commonenums.StatusEnable {
		return nil, authFailure("社交平台未配置")
	}
	cred := provider.Credentials{ClientID: found.ClientID, ClientSecret: found.ClientSecret}
	if found.AgentID != nil {
		cred.AgentID = *found.AgentID
	}
	if found.PublicKey != nil {
		cred.PublicKey = *found.PublicKey
	}
	request, err := s.platform.NewRequest(socialType, cred, redirectURI)
	if err != nil {
		var authErr *provider.AuthError
		if errors.As(err, &authErr) {
			return nil, authFailure(authErr.Msg)
		}
		return nil, err
	}
	return &builtRequest{request: request, clientID: found.ID, fingerprint: clientFingerprint(found)}, nil
}

// stateBinding 授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。
func stateBinding(ts tenant.Scope, userType int, socialType int32, clientID int64) string {
	tenantID, _ := ts.ID()
	return fmt.Sprintf("%d:%d:%d:%d", tenantID, userType, socialType, clientID)
}

// GetAuthorizeURL Java getAuthorizeUrl：state 为去掉连字符的 UUID，写入 Redis 24 小时。小程序没有授权地址，按系统异常。
func (s *Service) GetAuthorizeURL(ctx context.Context, ts tenant.Scope, socialType int32, userType int, redirectURI string) (string, error) {
	built, err := s.buildAuthRequest(ctx, ts, socialType, userType, &redirectURI)
	if err != nil {
		return "", err
	}
	state := strings.ReplaceAll(uuid.NewString(), "-", "")
	url, err := built.request.AuthorizeURL(ctx, state, stateBinding(ts, userType, socialType, built.clientID))
	if errors.Is(err, provider.ErrAuthorizeUnsupported) {
		return "", fmt.Errorf("%s 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code", built.request.Source().Name())
	}
	var authErr *provider.AuthError
	if errors.As(err, &authErr) {
		return "", authFailure(authErr.Msg)
	}
	return url, err
}

// getAuthUser Java getAuthUser：失败报授权失败（JustAuth 文案）；没有用户标识报「未获取到用户标识」。运行日志不记 state 与授权码。
func (s *Service) getAuthUser(ctx context.Context, ts tenant.Scope, userType int, socialType int32, built *builtRequest, code, state string) (*provider.AuthUser, error) {
	user, err := built.request.Login(ctx, code, state, stateBinding(ts, userType, socialType, built.clientID))
	var authErr *provider.AuthError
	switch {
	case errors.As(err, &authErr):
		slog.Info("[getAuthUser][请求社交平台]", "socialType", socialType, "code", authErr.Code, "msg", authErr.Msg)
		return nil, authFailure(authErr.Msg)
	case err != nil:
		return nil, err
	}
	slog.Info("[getAuthUser][请求社交平台]", "socialType", socialType, "code", 2000)
	if strings.TrimSpace(user.UUID) == "" {
		return nil, authFailure("未获取到用户标识")
	}
	return user, nil
}

// ========== 社交用户 ==========

func userQuery(ctx context.Context, tx *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableSocialUser), model.TableSocialUser)
}

func bindQuery(ctx context.Context, tx *gorm.DB, ts tenant.Scope) *gorm.DB {
	return db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableSocialUserBind), model.TableSocialUserBind)
}

// GetSocialUser SocialUserServiceImpl#getSocialUser。
func (s *Service) GetSocialUser(ctx context.Context, ts tenant.Scope, id int64) (*model.SocialUser, error) {
	var rows []model.SocialUser
	if err := userQuery(ctx, s.db, ts).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// saveSocialUser Java authSocialUser 的保存部分：按 type + openid（取编号最小的一条）更新，否则插入。
// 不保存可复用的授权材料：token 为 NULL、code 为空串、state 为 NULL，原始数据去掉凭据字段；昵称、头像超过列宽时
// 截断，昵称为空时插入空串（Java 写库失败）。
func (s *Service) saveSocialUser(ctx context.Context, tx *gorm.DB, ts tenant.Scope, socialType int32, user *provider.AuthUser, operator *int64) (*model.SocialUser, error) {
	rawToken := provider.FitColumn(user.Token.RawTokenJSON())
	rawUser := provider.RawUserInfoJSON(user.RawUserInfo)
	var nickname, avatar *string
	if user.Nickname != nil {
		value := clip(*user.Nickname, nicknameMaxChars)
		nickname = &value
	}
	if user.Avatar != nil {
		value := clip(*user.Avatar, avatarMaxChars)
		avatar = &value
	}
	var existing []model.SocialUser
	if err := userQuery(ctx, tx, ts).Where("type = ? AND openid = ?", socialType, user.UUID).
		Order("id").Limit(1).Find(&existing).Error; err != nil {
		return nil, err
	}
	var id int64
	if len(existing) > 0 {
		id = existing[0].ID
		values := map[string]any{
			"type": socialType, "code": "", "state": nil, "token": nil, "openid": user.UUID,
			"raw_token_info": rawToken, "raw_user_info": rawUser,
		}
		db.SetIfNotNil(values, "nickname", nickname)
		db.SetIfNotNil(values, "avatar", avatar)
		if _, err := db.Updates(userQuery(ctx, tx, ts).Where("id = ?", id), values, operator); err != nil {
			return nil, err
		}
	} else {
		tenantID, err := ts.InsertID()
		if err != nil {
			return nil, err
		}
		row := &model.SocialUser{
			Type: int(socialType), Openid: user.UUID, RawTokenInfo: rawToken, Avatar: avatar, RawUserInfo: rawUser,
			Code: "", TenantID: tenantID,
		}
		if nickname != nil {
			row.Nickname = *nickname
		}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableSocialUser, row, operator); err != nil {
			return nil, err
		}
		id = row.ID
	}
	var rows []model.SocialUser
	if err := userQuery(ctx, tx, ts).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, errors.New("社交用户不能为空")
	}
	return &rows[0], nil
}

// continuation 接续记录的值：换码得到的社交用户与当时社交客户端的凭据指纹。
type continuation struct {
	SocialUserID      int64  `json:"socialUserId"`
	ClientFingerprint string `json:"clientFingerprint"`
}

// continuationKey 按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。
func continuationKey(tenantID int64, userType int, socialType int32, code, state string) string {
	digest := sha256.Sum256([]byte(code + "\n" + state))
	return fmt.Sprintf("%s%d:%d:%d:%s", continuationKeyPrefix, tenantID, userType, socialType, hex.EncodeToString(digest[:]))
}

// GetSocialUserByCode Java getSocialUserByCode（社交登录）：校验并消费 state、向平台换取用户并保存，再查绑定的用户编号
// （没有绑定时为 nil）。不在事务里，与 Java 一致。未绑定时写一条 10 分钟的接续记录，供随后带同一 code、state 的
// 账号密码登录在密码通过后取用（见 BindSocialUser）。
func (s *Service) GetSocialUserByCode(ctx context.Context, ts tenant.Scope, userType int, socialType int32, code, state string) (*int64, error) {
	built, err := s.buildAuthRequest(ctx, ts, socialType, userType, nil)
	if err != nil {
		return nil, err
	}
	user, err := s.getAuthUser(ctx, ts, userType, socialType, built, code, state)
	if err != nil {
		return nil, err
	}
	saved, err := s.saveSocialUser(ctx, s.db, ts, socialType, user, nil)
	if err != nil {
		return nil, err
	}
	bind, err := selectOne[model.SocialUserBind](bindQuery(ctx, s.db, ts).
		Where("user_type = ? AND social_user_id = ?", userType, saved.ID), "社交绑定")
	if err != nil {
		return nil, err
	}
	if bind != nil {
		return &bind.UserID, nil
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return nil, err
	}
	value, err := json.Marshal(continuation{SocialUserID: saved.ID, ClientFingerprint: built.fingerprint})
	if err != nil {
		return nil, err
	}
	if err := s.redis.Set(ctx, continuationKey(tenantID, userType, socialType, code, state), value, continuationTTL).Err(); err != nil {
		return nil, err
	}
	return nil, nil
}

// BindPurpose 绑定的用途：账号密码登录时可以取用社交登录留下的接续记录；个人中心绑定只向平台换码。
type BindPurpose int

const (
	BindForLogin BindPurpose = iota + 1
	BindForProfile
)

// BindSocialUser Java bindSocialUser：取得社交用户后，在一个事务里锁定被绑定的用户（本租户、未删除、未禁用）、保存
// 社交用户、删除该社交用户已有的绑定与该用户在同一平台的绑定，再插入新绑定。平台请求在事务外。返回 openid。
func (s *Service) BindSocialUser(ctx context.Context, ts tenant.Scope, userID int64, userType int, socialType int32, code, state string, operator *int64, purpose BindPurpose) (string, error) {
	built, err := s.buildAuthRequest(ctx, ts, socialType, userType, nil)
	if err != nil {
		return "", err
	}
	var continuedID *int64
	if purpose == BindForLogin {
		tenantID, err := ts.InsertID()
		if err != nil {
			return "", err
		}
		value, err := s.redis.GetDel(ctx, continuationKey(tenantID, userType, socialType, code, state)).Result()
		switch {
		case errors.Is(err, goredis.Nil):
		case err != nil:
			return "", err
		default:
			var record continuation
			if err := json.Unmarshal([]byte(value), &record); err != nil {
				return "", err
			}
			if record.ClientFingerprint != built.fingerprint {
				return "", authFailure("社交平台配置已变更，请重新授权")
			}
			continuedID = &record.SocialUserID
		}
	}
	var fetched *provider.AuthUser
	if continuedID == nil {
		if fetched, err = s.getAuthUser(ctx, ts, userType, socialType, built, code, state); err != nil {
			return "", err
		}
	}
	var openid string
	err = s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var users []model.AdminUser
		if err := db.NotDeleted(ts.Table(tx.WithContext(ctx), model.TableUsers), model.TableUsers).Where("id = ?", userID).
			Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate}).Limit(1).Find(&users).Error; err != nil {
			return err
		}
		if len(users) == 0 {
			return exception.New(enums.UserNotExists)
		}
		if users[0].Status == commonenums.StatusDisable {
			return exception.New(enums.UserIsDisable, users[0].Nickname)
		}
		var socialUser *model.SocialUser
		if continuedID != nil {
			var rows []model.SocialUser
			if err := userQuery(ctx, tx, ts).Where("id = ?", *continuedID).
				Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate}).Limit(1).Find(&rows).Error; err != nil {
				return err
			}
			if len(rows) == 0 {
				return authFailure("社交用户不存在，请重新授权")
			}
			socialUser = &rows[0]
		} else {
			var err error
			if socialUser, err = s.saveSocialUser(ctx, tx, ts, socialType, fetched, operator); err != nil {
				return err
			}
		}
		if _, err := db.MarkDeleted(bindQuery(ctx, tx, ts).Where("user_type = ? AND social_user_id = ?", userType, socialUser.ID),
			model.TableSocialUserBind); err != nil {
			return err
		}
		if _, err := db.MarkDeleted(bindQuery(ctx, tx, ts).Where("user_type = ? AND user_id = ? AND social_type = ?", userType, userID, socialUser.Type),
			model.TableSocialUserBind); err != nil {
			return err
		}
		tenantID, err := ts.InsertID()
		if err != nil {
			return err
		}
		bind := &model.SocialUserBind{UserID: userID, UserType: userType, SocialType: socialUser.Type, SocialUserID: socialUser.ID, TenantID: tenantID}
		if err := db.InsertRow(tx.WithContext(ctx), model.TableSocialUserBind, bind, operator); err != nil {
			return err
		}
		openid = socialUser.Openid
		return nil
	})
	return openid, err
}

// UnbindSocialUser Java unbindSocialUser：按 type + openid 找社交用户（取编号最小的一条），找不到报 1_002_018_001；
// 删除本人在该平台的全部绑定（同 Java）。type 或 openid 为 null 时同样找不到。
func (s *Service) UnbindSocialUser(ctx context.Context, ts tenant.Scope, userID int64, userType int, socialType *int32, openid *string) error {
	if socialType == nil || openid == nil {
		return exception.New(enums.SocialUserNotFound)
	}
	var rows []model.SocialUser
	if err := userQuery(ctx, s.db, ts).Where("type = ? AND openid = ?", *socialType, *openid).Order("id").Limit(1).Find(&rows).Error; err != nil {
		return err
	}
	if len(rows) == 0 {
		return exception.New(enums.SocialUserNotFound)
	}
	_, err := db.MarkDeleted(bindQuery(ctx, s.db, ts).Where("user_type = ? AND user_id = ? AND social_type = ?", userType, userID, rows[0].Type),
		model.TableSocialUserBind)
	return err
}

// GetSocialUserList Java getSocialUserList：用户的绑定 → 社交用户（按编号升序）。
func (s *Service) GetSocialUserList(ctx context.Context, ts tenant.Scope, userID int64, userType int) ([]model.SocialUser, error) {
	var socialUserIDs []int64
	if err := bindQuery(ctx, s.db, ts).Where("user_id = ? AND user_type = ?", userID, userType).
		Pluck("social_user_id", &socialUserIDs).Error; err != nil {
		return nil, err
	}
	if len(socialUserIDs) == 0 {
		return []model.SocialUser{}, nil
	}
	var rows []model.SocialUser
	err := userQuery(ctx, s.db, ts).Where("id IN ?", socialUserIDs).Order("id").Find(&rows).Error
	return rows, err
}

// GetSocialUserPage SocialUserMapper#selectPage：type 精确，nickname、openid 模糊，createTime 区间，按 id 倒序。
func (s *Service) GetSocialUserPage(ctx context.Context, ts tenant.Scope, req *SocialUserPageReqVO) (web.PageResult[SocialUserRespVO], error) {
	var rows []model.SocialUser
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(userQuery(ctx, s.db, ts), "type", req.Type)
		q = db.LikeIfPresent(q, "nickname", req.Nickname)
		q = db.LikeIfPresent(q, "openid", req.Openid)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[SocialUserRespVO]{}, err
	}
	return web.MapPage(total, rows, UserRespOf), nil
}
