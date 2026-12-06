package token

import (
	"context"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// AccessTokenPageReq OAuth2AccessTokenPageReqVO。
type AccessTokenPageReq struct {
	Page     web.PageParam
	UserID   *int64
	UserType *int32
	ClientID *string
}

// GetAccessTokenPage OAuth2AccessTokenMapper#selectPage：请求租户内 user_id、user_type 精确，client_id 模糊，
// 只取未过期的（expires_time 晚于当前时间），按 id 倒序。
func (s *Service) GetAccessTokenPage(ctx context.Context, scope tenant.Scope, req *AccessTokenPageReq) (int64, []model.OAuth2AccessToken, error) {
	now := time.Now()
	var rows []model.OAuth2AccessToken
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(accessQuery(ctx, s.db, scope), "user_id", req.UserID)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		return db.LikeIfPresent(q, "client_id", req.ClientID).Where("expires_time > ?", now)
	}, "id DESC", req.Page, &rows)
	return total, rows, err
}
