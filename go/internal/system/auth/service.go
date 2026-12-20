// Package auth 管理端认证，对应 Java AuthController 与 AdminAuthServiceImpl。
//
// 登录流程不在事务里：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。
package auth

import (
	"cmp"
	"context"
	"log/slog"
	"slices"

	"yudao-server-family/go/internal/framework/captcha"
	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/logger/loginlog"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/oauth2/token"
	"yudao-server-family/go/internal/system/permission"
	"yudao-server-family/go/internal/system/social"
	"yudao-server-family/go/internal/system/user"
)

// Client 请求方信息，写登录日志用。Operator 为请求携带的有效登录令牌对应的用户（审计字段 creator、updater），
// 匿名请求为 nil。
type Client struct {
	IP        string
	UserAgent string
	Operator  *int64
}

// Service 认证服务。
type Service struct {
	users         *user.Service
	tokens        *token.Service
	loginLogs     *loginlog.Service
	permissions   *permission.Service
	captcha       *captcha.Engine
	captchaEnable bool
	smsDeps       SmsDeps
	social        *social.Service
	qrcodes       *QrcodeStore
}

// SetSocial 设置社交服务（社交登录、登录时绑定）。
func (s *Service) SetSocial(service *social.Service) {
	s.social = service
}

// NewService 构造认证服务。captchaEnable 对应 yudao.captcha.enable。
func NewService(users *user.Service, tokens *token.Service, loginLogs *loginlog.Service, permissions *permission.Service,
	engine *captcha.Engine, captchaEnable bool) *Service {
	return &Service{users: users, tokens: tokens, loginLogs: loginLogs, permissions: permissions, captcha: engine, captchaEnable: captchaEnable}
}

func (s *Service) createLoginLog(ctx context.Context, scope tenant.Scope, client Client, userID *int64, userType int, username string, logType int64, result int) error {
	err := s.loginLogs.CreateLoginLog(ctx, scope, loginlog.CreateReq{
		LogType: logType, UserID: userID, UserType: userType, Username: username,
		Result: result, UserIP: client.IP, UserAgent: client.UserAgent, Operator: client.Operator,
	})
	if err != nil {
		return err
	}
	if userID != nil && result == enums.LoginResultSuccess && logType != enums.LoginLogTypeLogout && logType != enums.LoginLogTypeLogoutDelete {
		return s.users.UpdateUserLogin(ctx, scope, *userID, client.IP, client.Operator)
	}
	return nil
}

// Login AdminAuthServiceImpl#login：验证码 → 账号密码 → 状态 → 记录日志并创建令牌。
func (s *Service) Login(ctx context.Context, scope tenant.Scope, client Client, req *AuthLoginReqVO) (*AuthLoginRespVO, error) {
	if err := s.validateCaptcha(ctx, scope, client, req); err != nil {
		return nil, err
	}
	found, err := s.authenticate(ctx, scope, client, req.Username, req.Password)
	if err != nil {
		return nil, err
	}
	if req.SocialType != nil {
		// 密码通过后绑定社交用户；可取用同一 code、state 的社交登录留下的接续记录（go/AGENTS.md「社交登录的差异」）
		if _, err := s.social.BindSocialUser(ctx, scope, found.ID, commonenums.UserTypeAdmin, *req.SocialType, *req.SocialCode,
			*req.SocialState, client.Operator, social.BindForLogin); err != nil {
			return nil, err
		}
	}
	return s.createTokenAfterLoginSuccess(ctx, scope, client, found, req.Username, enums.LoginLogTypeUsername)
}

// validateCaptcha 开启验证码时先按 CodeEnableGroup 校验非空，再做二次校验；不通过时记 CAPTCHA_CODE_ERROR 日志。
func (s *Service) validateCaptcha(ctx context.Context, scope tenant.Scope, client Client, req *AuthLoginReqVO) error {
	if !s.captchaEnable {
		return nil
	}
	if req.CaptchaVerification == nil || *req.CaptchaVerification == "" {
		return exception.InvalidParam("验证码不能为空")
	}
	message, passed, err := s.captcha.Verification(ctx, *req.CaptchaVerification)
	if err != nil {
		return err
	}
	if passed {
		return nil
	}
	if err := s.createLoginLog(ctx, scope, client, nil, commonenums.UserTypeAdmin, req.Username, enums.LoginLogTypeUsername, enums.LoginResultCaptchaCodeError); err != nil {
		return err
	}
	return exception.New(enums.AuthLoginCaptchaCodeError, message)
}

// authenticate AdminAuthServiceImpl#authenticate。
func (s *Service) authenticate(ctx context.Context, scope tenant.Scope, client Client, username, password string) (*model.AdminUser, error) {
	found, err := s.users.GetUserByUsername(ctx, scope, username)
	if err != nil {
		return nil, err
	}
	if found == nil {
		if err := s.createLoginLog(ctx, scope, client, nil, commonenums.UserTypeAdmin, username, enums.LoginLogTypeUsername, enums.LoginResultBadCredentials); err != nil {
			return nil, err
		}
		return nil, exception.New(enums.AuthLoginBadCredentials)
	}
	if !s.users.IsPasswordMatch(password, found.Password) {
		if err := s.createLoginLog(ctx, scope, client, &found.ID, commonenums.UserTypeAdmin, username, enums.LoginLogTypeUsername, enums.LoginResultBadCredentials); err != nil {
			return nil, err
		}
		return nil, exception.New(enums.AuthLoginBadCredentials)
	}
	if err := s.validateUserStatus(ctx, scope, client, found, username, enums.LoginLogTypeUsername); err != nil {
		return nil, err
	}
	return found, nil
}

func (s *Service) validateUserStatus(ctx context.Context, scope tenant.Scope, client Client, found *model.AdminUser, username string, logType int64) error {
	if found.Status != commonenums.StatusDisable {
		return nil
	}
	if err := s.createLoginLog(ctx, scope, client, &found.ID, commonenums.UserTypeAdmin, username, logType, enums.LoginResultUserDisabled); err != nil {
		return err
	}
	return exception.New(enums.AuthLoginUserDisabled)
}

func (s *Service) createTokenAfterLoginSuccess(ctx context.Context, scope tenant.Scope, client Client, found *model.AdminUser, username string, logType int64) (*AuthLoginRespVO, error) {
	if err := s.validateUserStatus(ctx, scope, client, found, username, logType); err != nil {
		return nil, err
	}
	if err := s.createLoginLog(ctx, scope, client, &found.ID, commonenums.UserTypeAdmin, username, logType, enums.LoginResultSuccess); err != nil {
		return nil, err
	}
	created, err := s.tokens.CreateAccessToken(ctx, scope, found.ID, commonenums.UserTypeAdmin, enums.OAuth2ClientIDDefault, client.Operator)
	if err != nil {
		return nil, err
	}
	return loginResp(created), nil
}

func loginResp(created *model.OAuth2AccessToken) *AuthLoginRespVO {
	return &AuthLoginRespVO{
		UserID: web.Long(created.UserID), AccessToken: created.AccessToken,
		RefreshToken: created.RefreshToken, ExpiresTime: web.Time(created.ExpiresTime),
	}
}

// RefreshToken AdminAuthServiceImpl#refreshToken；请求带有效访问令牌时，新令牌的审计字段记该用户。
func (s *Service) RefreshToken(ctx context.Context, scope tenant.Scope, client Client, refreshToken string) (*AuthLoginRespVO, error) {
	created, err := s.tokens.RefreshAccessToken(ctx, scope, refreshToken, enums.OAuth2ClientIDDefault, client.Operator)
	if err != nil {
		return nil, err
	}
	return loginResp(created), nil
}

// Logout AdminAuthServiceImpl#logout：令牌不存在时什么都不做；删除成功后记录登出日志。
func (s *Service) Logout(ctx context.Context, scope tenant.Scope, client Client, accessToken string) error {
	return s.logout(ctx, scope, client, accessToken, enums.LoginLogTypeLogout)
}

// logout AdminAuthServiceImpl#logout(token, logType)：主动登出为 LOGOUT_SELF，管理端删除令牌为 LOGOUT_DELETE。
func (s *Service) logout(ctx context.Context, scope tenant.Scope, client Client, accessToken string, logType int64) error {
	removed, err := s.tokens.RemoveAccessToken(ctx, scope, accessToken, client.Operator)
	if err != nil || removed == nil {
		return err
	}
	username := ""
	if removed.UserType == commonenums.UserTypeAdmin {
		found, err := s.users.GetUser(ctx, nil, scope, removed.UserID)
		if err != nil {
			return err
		}
		if found != nil {
			username = found.Username
		}
	}
	return s.createLoginLog(ctx, scope, client, &removed.UserID, removed.UserType, username, logType, enums.LoginResultSuccess)
}

// GetPermissionInfo AuthController#getPermissionInfo（@DataPermission(enable = false)）。用户不存在时返回 nil。
func (s *Service) GetPermissionInfo(ctx context.Context, scope tenant.Scope, userID int64) (*AuthPermissionInfoRespVO, error) {
	found, err := s.users.GetUser(ctx, nil, scope, userID)
	if err != nil || found == nil {
		return nil, err
	}
	result := &AuthPermissionInfoRespVO{User: userVO(found), Roles: []string{}, Permissions: []string{}, Menus: []MenuVO{}}
	roleIDs, err := s.permissions.GetUserRoleIDListByUserID(ctx, scope, userID)
	if err != nil || len(roleIDs) == 0 {
		return result, err
	}
	roles, err := s.permissions.GetRoleList(ctx, scope, roleIDs)
	if err != nil {
		return nil, err
	}
	roles = permission.EnableRoles(roles)
	menuIDs, err := s.permissions.GetRoleMenuListByRoleID(ctx, scope, roles)
	if err != nil {
		return nil, err
	}
	menus, err := s.permissions.GetMenuList(ctx, menuIDs)
	if err != nil {
		return nil, err
	}
	menus = permission.FilterDisableMenus(menus)
	result.Roles = distinct(roles, func(role model.Role) string { return role.Code })
	result.Permissions = distinct(menus, func(menu model.Menu) string { return menu.Permission })
	result.Menus = buildMenuTree(menus)
	return result, nil
}

func userVO(found *model.AdminUser) UserVO {
	return UserVO{
		ID: web.Long(found.ID), Nickname: found.Nickname, Avatar: found.Avatar,
		DeptID: web.LongPtr(found.DeptID), Username: found.Username, Email: found.Email,
	}
}

// distinct Java convertSet（HashSet，无序）：这里按首次出现顺序去重。
func distinct[T any](items []T, key func(T) string) []string {
	seen := map[string]bool{}
	result := []string{}
	for _, item := range items {
		value := key(item)
		if !seen[value] {
			seen[value] = true
			result = append(result, value)
		}
	}
	return result
}

// buildMenuTree AuthConvert#buildMenuTree：去掉按钮，按 sort 稳定排序，挂到父节点下；找不到父节点的丢弃。
func buildMenuTree(menus []model.Menu) []MenuVO {
	menus = slices.DeleteFunc(slices.Clone(menus), func(menu model.Menu) bool { return menu.Type == enums.MenuTypeButton })
	slices.SortStableFunc(menus, func(a, b model.Menu) int { return cmp.Compare(a.Sort, b.Sort) })
	ids := make(map[int64]bool, len(menus))
	for _, menu := range menus {
		ids[menu.ID] = true
	}
	for _, menu := range menus {
		if menu.ParentID != enums.MenuIDRoot && !ids[menu.ParentID] {
			slog.Info("[buildRouterTree] 找不到父资源", "id", menu.ID, "parentId", menu.ParentID)
		}
	}
	var childrenOf func(parent int64, depth int) []MenuVO
	childrenOf = func(parent int64, depth int) []MenuVO {
		var result []MenuVO
		for _, menu := range menus {
			if menu.ParentID != parent || menu.ID == parent {
				continue
			}
			node := MenuVO{
				ID: web.Long(menu.ID), ParentID: web.Long(menu.ParentID), Name: menu.Name, Path: menu.Path,
				Component: menu.Component, ComponentName: menu.ComponentName, Icon: menu.Icon,
				Visible: bool(menu.Visible), KeepAlive: bool(menu.KeepAlive), AlwaysShow: bool(menu.AlwaysShow),
			}
			if depth < len(menus) {
				node.Children = childrenOf(menu.ID, depth+1)
			}
			result = append(result, node)
		}
		return result
	}
	tree := childrenOf(enums.MenuIDRoot, 0)
	if tree == nil {
		return []MenuVO{}
	}
	return tree
}
