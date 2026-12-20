package auth

import (
	"context"

	"github.com/gin-gonic/gin"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/social"
)

// AuthSocialLoginReqVO 管理后台 - 社交绑定登录 Request VO。
type AuthSocialLoginReqVO struct {
	Type  *int32  `json:"type" validate:"required,oneof=10 20 30 31 32 34 40 50 60" msg:"required=社交平台的类型不能为空;oneof=必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"`
	Code  *string `json:"code" validate:"notempty" msg:"notempty=授权码不能为空"`
	State *string `json:"state" validate:"notempty" msg:"notempty=state 不能为空"`
}

// Check 授权码与 state 的长度（Go 额外的限制，见「社交登录的差异」）。
func (r *AuthSocialLoginReqVO) Check() string {
	if !social.WithinAuthParamLen(r.Code) {
		return social.AuthCodeTooLong
	}
	if !social.WithinAuthParamLen(r.State) {
		return social.AuthStateTooLong
	}
	return ""
}

// SocialAuthorizeURL AdminAuthServiceImpl 经 SocialClientService#getAuthorizeUrl：管理员类型的社交客户端。
func (s *Service) SocialAuthorizeURL(ctx context.Context, scope tenant.Scope, socialType int32, redirectURI string) (string, error) {
	return s.social.GetAuthorizeURL(ctx, scope, socialType, commonenums.UserTypeAdmin, redirectURI)
}

// SocialLogin AdminAuthServiceImpl#socialLogin：授权码换取社交用户 → 绑定的管理员（没有绑定报 1_002_000_005）→
// 用户存在 → 状态 → 记录登录日志（101，账号为用户名）并创建令牌。
func (s *Service) SocialLogin(ctx context.Context, scope tenant.Scope, client Client, req *AuthSocialLoginReqVO) (*AuthLoginRespVO, error) {
	userID, err := s.social.GetSocialUserByCode(ctx, scope, commonenums.UserTypeAdmin, *req.Type, *req.Code, *req.State)
	if err != nil {
		return nil, err
	}
	if userID == nil {
		return nil, exception.New(enums.AuthThirdLoginNotBind)
	}
	found, err := s.users.GetUser(ctx, nil, scope, *userID)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.UserNotExists)
	}
	return s.createTokenAfterLoginSuccess(ctx, scope, client, found, found.Username, enums.LoginLogTypeSocial)
}

// socialAuthRedirect 社交授权的跳转地址。Java：AuthController#socialLogin，@PermitAll；type、redirectUri 都必填。
func (h *Handler) socialAuthRedirect(c *gin.Context) {
	params := web.ParamsOf(c)
	socialType, err := params.RequiredInt("type")
	if err != nil {
		web.Fail(c, err)
		return
	}
	redirectURI, err := params.RequiredString("redirectUri")
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	url, err := h.service.SocialAuthorizeURL(c.Request.Context(), scope, socialType, redirectURI)
	web.Respond(c, url, err)
}

// socialLogin 社交快捷登录，使用 code 授权码。Java：AuthController#socialQuickLogin，@PermitAll。
func (h *Handler) socialLogin(c *gin.Context) {
	req, err := web.Bind[AuthSocialLoginReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.SocialLogin(c.Request.Context(), scope, clientOf(c), req)
	web.Respond(c, resp, err)
}
