package auth

import (
	"context"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/sms"
)

// AuthSmsSendReqVO 管理后台 - 发送手机验证码 Request VO（含父类 CaptchaVerificationReqVO）。
type AuthSmsSendReqVO struct {
	CaptchaVerification *string `json:"captchaVerification"`
	Mobile              *string `json:"mobile" validate:"notempty,mobile" msg:"notempty=手机号不能为空;mobile=手机号格式不正确"`
	Scene               *int32  `json:"scene" validate:"required,oneof=1 2 3 4 5 21 22 23" msg:"required=发送场景不能为空;oneof=必须在指定范围 [1, 2, 3, 4, 5, 21, 22, 23]"`
}

// AuthSmsLoginReqVO 管理后台 - 短信验证码的登录 Request VO。
type AuthSmsLoginReqVO struct {
	Mobile *string `json:"mobile" validate:"notempty,mobile" msg:"notempty=手机号不能为空;mobile=手机号格式不正确"`
	Code   *string `json:"code" validate:"notempty" msg:"notempty=验证码不能为空"`
}

// AuthResetPasswordReqVO 管理后台 - 短信重置账号密码 Request VO。
type AuthResetPasswordReqVO struct {
	Password *string `json:"password" validate:"notempty,length=4-16" msg:"notempty=密码不能为空;length=密码长度为 4-16 位"`
	Mobile   *string `json:"mobile" validate:"notempty,mobile" msg:"notempty=手机号不能为空;mobile=手机号格式不正确"`
	Code     *string `json:"code" validate:"notempty" msg:"notempty=手机手机短信验证码不能为空"`
}

// SmsDeps 短信登录、找回密码用到的依赖。
type SmsDeps struct {
	DB  *gorm.DB
	Sms *sms.Service
}

// SetSmsDeps 装配短信相关依赖。
func (s *Service) SetSmsDeps(deps SmsDeps) {
	s.smsDeps = deps
}

// SendSmsCode AdminAuthServiceImpl#sendSmsCode：找回密码场景先做图形验证码校验（关闭验证码时跳过），再校验手机号对应
// 的用户存在，然后发送验证码。
func (s *Service) SendSmsCode(ctx context.Context, scope tenant.Scope, client Client, req *AuthSmsSendReqVO) error {
	if *req.Scene == enums.SmsSceneAdminResetPassword && s.captchaEnable {
		if req.CaptchaVerification == nil || *req.CaptchaVerification == "" {
			return exception.InvalidParam("验证码不能为空")
		}
		message, passed, err := s.captcha.Verification(ctx, *req.CaptchaVerification)
		if err != nil {
			return err
		}
		if !passed {
			return exception.New(enums.AuthRegisterCaptchaCodeError, message)
		}
	}
	found, err := s.users.GetUserByMobile(ctx, nil, scope, *req.Mobile)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.AuthMobileNotExists)
	}
	return s.smsDeps.Sms.SendSmsCode(ctx, scope, client.Operator, *req.Mobile, int(*req.Scene), client.IP)
}

// SmsLogin AdminAuthServiceImpl#smsLogin：使用验证码（不在事务里）→ 按手机号取用户（不存在报 1_002_003_003）→ 记录
// 登录日志（类型 103，账号为手机号）并创建令牌。
func (s *Service) SmsLogin(ctx context.Context, scope tenant.Scope, client Client, req *AuthSmsLoginReqVO) (*AuthLoginRespVO, error) {
	if err := s.smsDeps.Sms.UseSmsCode(ctx, nil, scope, client.Operator, *req.Mobile, *req.Code, enums.SmsSceneAdminLogin, client.IP); err != nil {
		return nil, err
	}
	found, err := s.users.GetUserByMobile(ctx, nil, scope, *req.Mobile)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.UserNotExists)
	}
	return s.createTokenAfterLoginSuccess(ctx, scope, client, found, *req.Mobile, enums.LoginLogTypeMobile)
}

// ResetPassword AdminAuthServiceImpl#resetPassword（@Transactional）：按手机号取用户（不存在报 1_002_003_010）→ 使用
// 验证码 → 更新密码，三步在同一事务、同一连接上；改密码失败时验证码不被消费。已有的令牌不吊销（同 Java）。请求带有效
// 令牌时提交后写「重置用户密码」操作日志，匿名时不写。
func (s *Service) ResetPassword(ctx context.Context, scope tenant.Scope, client Client, op operatelog.Request, req *AuthResetPasswordReqVO) error {
	var record *operatelog.Record
	err := s.smsDeps.DB.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		found, err := s.users.GetUserByMobile(ctx, tx, scope, *req.Mobile)
		if err != nil {
			return err
		}
		if found == nil {
			return exception.New(enums.UserMobileNotExists)
		}
		if err := s.smsDeps.Sms.UseSmsCode(ctx, tx, scope, client.Operator, *req.Mobile, *req.Code, enums.SmsSceneAdminResetPassword, client.IP); err != nil {
			return err
		}
		// 免登录接口没有登录用户，数据权限规则不生效
		record, err = s.users.UpdateUserPasswordTx(ctx, tx, op, scope, datapermission.Ignore("找回密码"), found.ID, *req.Password)
		return err
	})
	if err != nil {
		return err
	}
	s.users.DispatchLog(ctx, scope, op, record)
	return nil
}

// sendSmsCode 发送手机验证码。Java：AuthController#sendLoginSmsCode，@PermitAll。
func (h *Handler) sendSmsCode(c *gin.Context) {
	var req AuthSmsSendReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	// 客户端断开不影响签发与发送（Java 的 Servlet 线程照常执行到底，JDBC 不随连接断开中断）：断开时仍在等锁的签发照常
	// 提交并发送，已提交的照常写发送日志，结果正常、不写 API 错误日志（e2e SmsCodeTest.test_disconnect_*，Java 9be291b8
	// 双库实跑）。修订前随请求取消：提交前断开即回滚，提交后断开按系统异常返回并写错误日志。停止服务时 HTTP 排空照常等它
	ctx := context.WithoutCancel(c.Request.Context())
	web.RespondTrue(c, h.service.SendSmsCode(ctx, scope, clientOf(c), &req))
}

// smsLogin 使用短信验证码登录。Java：AuthController#smsLogin，@PermitAll。
func (h *Handler) smsLogin(c *gin.Context) {
	var req AuthSmsLoginReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.SmsLogin(c.Request.Context(), scope, clientOf(c), &req)
	web.Respond(c, resp, err)
}

// resetPassword 重置密码。Java：AuthController#resetPassword，@PermitAll。
func (h *Handler) resetPassword(c *gin.Context) {
	var req AuthResetPasswordReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.ResetPassword(c.Request.Context(), scope, clientOf(c), web.OperateRequest(c), &req))
}
