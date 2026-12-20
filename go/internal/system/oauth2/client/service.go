// Package client OAuth2 客户端，对应 Java OAuth2ClientServiceImpl#validOAuthClientFromCache（本阶段只用到校验）。
//
// 与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
package client

import (
	"context"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 客户端服务。system_oauth2_client 没有 tenant_id 列。
type Service struct {
	db *gorm.DB
}

// NewService 构造客户端服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// ValidOAuthClient 客户端存在且启用（不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传）。
func (s *Service) ValidOAuthClient(ctx context.Context, clientID string) (*model.OAuth2Client, error) {
	var rows []model.OAuth2Client
	query := db.NotDeleted(s.db.WithContext(ctx).Table(model.TableOAuth2Client), model.TableOAuth2Client)
	if err := query.Where("client_id = ?", clientID).Order("id").Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, exception.New(enums.OAuth2ClientNotExists)
	}
	if rows[0].Status == commonenums.StatusDisable {
		return nil, exception.New(enums.OAuth2ClientDisable)
	}
	return &rows[0], nil
}
