package auth

import (
	"context"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
)

// AuthRegisterReqVO 管理后台 - Register Request VO（含父类 CaptchaVerificationReqVO）。
type AuthRegisterReqVO struct {
	CaptchaVerification *string `json:"captchaVerification"`
	Username            *string `json:"username" validate:"notblank,length=4-30,auth_username" msg:"notblank=用户账号不能为空;length=用户账号长度为 4-30 个字符;auth_username=用户账号由 数字、字母 组成"`
	Nickname            *string `json:"nickname" validate:"notblank,length=0-30" msg:"notblank=用户昵称不能为空;length=用户昵称长度不能超过 30 个字符"`
	Password            *string `json:"password" validate:"notempty,length=4-16" msg:"notempty=密码不能为空;length=密码长度为 4-16 位"`
}

// Register AdminAuthServiceImpl#register：图形验证码（不通过报 1_002_000_008，不写登录日志）→ 注册用户 → 记录登录日志
// （类型 100，账号为请求的账号）并创建令牌。
func (s *Service) Register(ctx context.Context, scope tenant.Scope, ds datapermission.Scope, client Client,
	req *AuthRegisterReqVO) (*AuthLoginRespVO, error) {
	if err := s.validateRegisterCaptcha(ctx, req.CaptchaVerification); err != nil {
		return nil, err
	}
	created, err := s.users.RegisterUser(ctx, scope, ds, client.Operator, *req.Username, *req.Nickname, *req.Password)
	if err != nil {
		return nil, err
	}
	return s.createTokenAfterLoginSuccess(ctx, scope, client, created, *req.Username, enums.LoginLogTypeUsername)
}

// validateRegisterCaptcha AdminAuthServiceImpl#validateCaptcha(AuthRegisterReqVO)：关闭验证码时跳过；开启时先按
// CodeEnableGroup 校验非空，再做二次校验。
func (s *Service) validateRegisterCaptcha(ctx context.Context, captchaVerification *string) error {
	if !s.captchaEnable {
		return nil
	}
	if captchaVerification == nil || *captchaVerification == "" {
		return exception.InvalidParam("验证码不能为空")
	}
	message, passed, err := s.captcha.Verification(ctx, *captchaVerification)
	if err != nil {
		return err
	}
	if !passed {
		return exception.New(enums.AuthRegisterCaptchaCodeError, message)
	}
	return nil
}

// register 注册用户。Java：AuthController#register，@PermitAll。
func (h *Handler) register(c *gin.Context) {
	var req AuthRegisterReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.Register(c.Request.Context(), ts, ds, clientOf(c), &req)
	web.Respond(c, resp, err)
}
