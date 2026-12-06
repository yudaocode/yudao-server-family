package token

import (
	"context"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// CleanRefreshToken OAuth2TokenServiceImpl#cleanRefreshToken：物理删除过期时间早于 exceedDay 天前的刷新令牌
// （全部租户，TokenCleanJob 标注 @TenantIgnore），每批 deleteLimit 行。
func (s *Service) CleanRefreshToken(ctx context.Context, exceedDay, deleteLimit int) (int, error) {
	return db.CleanBefore(ctx, s.db, model.TableOAuth2RefreshToken, "expires_time", web.TimeZone(), exceedDay, deleteLimit)
}

// CleanAccessToken OAuth2TokenServiceImpl#cleanAccessToken：物理删除过期时间早于 exceedDay 天前的访问令牌
// （全部租户），每批 deleteLimit 行。Redis 里的令牌缓存按自身的过期时间失效，不在这里删除（同 Java）。
func (s *Service) CleanAccessToken(ctx context.Context, exceedDay, deleteLimit int) (int, error) {
	return db.CleanBefore(ctx, s.db, model.TableOAuth2AccessToken, "expires_time", web.TimeZone(), exceedDay, deleteLimit)
}
