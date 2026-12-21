package user

import (
	"context"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/datapermission"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// registerEnabledKey AdminUserServiceImpl.USER_REGISTER_ENABLED_KEY。
const registerEnabledKey = "system.user.register-enabled"

// RegisterUser AdminUserServiceImpl#registerUser（不在事务里，每条语句各自提交）：注册开关的值不是 "true" 时拒绝 →
// 租户账号额度（计数受数据权限约束：匿名注册没有登录用户、不限范围）→ 账号唯一 → 插入开启状态的用户。返回的用户只带
// 编号、账号、昵称与状态，供随后的登录使用。operator 为请求携带的有效令牌对应的用户（审计字段），匿名为 nil。
func (s *Service) RegisterUser(ctx context.Context, ts tenant.Scope, ds datapermission.Scope, operator *int64,
	username, nickname, password string) (*model.AdminUser, error) {
	enabled, err := s.deps.Configs.GetConfigValueByKey(ctx, registerEnabledKey)
	if err != nil {
		return nil, err
	}
	if enabled == nil || *enabled != "true" {
		return nil, exception.New(enums.UserRegisterDisabled)
	}
	if err := s.validateAccountCount(ctx, s.db, ts, ds); err != nil {
		return nil, err
	}
	if _, err := s.validateUserForCreateOrUpdate(ctx, s.db, ts, nil, &UserSaveReqVO{Username: &username}); err != nil {
		return nil, err
	}
	encoded, err := EncodePassword(password)
	if err != nil {
		return nil, err
	}
	tenantID, err := ts.InsertID()
	if err != nil {
		return nil, err
	}
	row := &userRow{Username: username, Password: encoded, Nickname: nickname, Status: commonenums.StatusEnable, TenantID: tenantID}
	if err := db.InsertRowFilled(s.db.WithContext(ctx), model.TableUsers, row, operator); err != nil {
		return nil, err
	}
	return &model.AdminUser{ID: row.ID, Username: row.Username, Nickname: row.Nickname, Status: row.Status}, nil
}
