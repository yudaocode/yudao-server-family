package token

import (
	"context"
	"log/slog"
	"slices"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// removeAdminUserTokensBatchSize Java REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE。
const removeAdminUserTokensBatchSize = 500

// RemoveAdminUserTokens OAuth2TokenServiceImpl#removeAdminUserTokens：在调用方事务里按租户删除这些管理员的授权码、
// 访问令牌（按主键升序逐个删）与刷新令牌，返回提交后要清理缓存的令牌值（访问令牌、它的刷新令牌、刷新令牌）。
// 调用方在 READ_COMMITTED 事务里先锁了用户行，并发签发会在锁用户行时等待并看到新状态。锁序统一为
// 用户行 → 刷新令牌行 → 访问令牌行（Java 先删访问令牌再删刷新令牌，Go 为与登出锁序一致先锁刷新令牌，删除结果不变）。
// 三处都是 deleteById、deleteByIds，填充 update_time 与 updater（operator，本次请求的登录用户）。
func (s *Service) RemoveAdminUserTokens(ctx context.Context, tx *gorm.DB, scope tenant.Scope, userIDs []int64, operator *int64) ([]string, error) {
	ids := distinctInOrder(userIDs)
	seen := map[string]bool{}
	var tokens []string
	add := func(value string) {
		if !seen[value] {
			seen[value] = true
			tokens = append(tokens, value)
		}
	}
	for start := 0; start < len(ids); start += removeAdminUserTokensBatchSize {
		batch := ids[start:min(start+removeAdminUserTokensBatchSize, len(ids))]
		var codeIDs []int64
		if err := db.NotDeleted(scope.Table(tx.WithContext(ctx), model.TableOAuth2Code), model.TableOAuth2Code).
			Where("user_id IN ? AND user_type = ?", batch, enums.UserTypeAdmin).Order("id").Pluck("id", &codeIDs).Error; err != nil {
			return nil, err
		}
		if len(codeIDs) > 0 {
			if _, err := db.MarkDeletedBy(scope.Table(tx.WithContext(ctx), model.TableOAuth2Code).Where("id IN ?", codeIDs),
				model.TableOAuth2Code, operator); err != nil {
				return nil, err
			}
		}
		var refreshTokens []model.OAuth2RefreshToken
		if err := refreshQuery(ctx, tx, scope).Where("user_id IN ? AND user_type = ?", batch, enums.UserTypeAdmin).
			Order("id").Find(&refreshTokens).Error; err != nil {
			return nil, err
		}
		// 先按主键锁刷新令牌行，再碰访问令牌行，与登出、刷新的锁序一致；按主键加锁避免无索引的用户条件扩大锁范围。
		// 加锁读取拿到最新已提交版本，被并发登出删掉的行就此排除。
		if ids := refreshIDsOf(refreshTokens); len(ids) > 0 {
			refreshTokens = nil
			if err := forUpdate(refreshQuery(ctx, tx, scope).Where("id IN ?", ids).Order("id")).Find(&refreshTokens).Error; err != nil {
				return nil, err
			}
		}
		var accessTokens []model.OAuth2AccessToken
		if err := accessQuery(ctx, tx, scope).Where("user_id IN ? AND user_type = ?", batch, enums.UserTypeAdmin).
			Order("id").Find(&accessTokens).Error; err != nil {
			return nil, err
		}
		for _, item := range accessTokens {
			if _, err := s.repo.deleteAccessTokenByID(ctx, tx, scope, item.ID, operator); err != nil {
				return nil, err
			}
		}
		if refreshIDs := refreshIDsOf(refreshTokens); len(refreshIDs) > 0 {
			if _, err := db.MarkDeletedBy(refreshQuery(ctx, tx, scope).Where("id IN ?", refreshIDs), model.TableOAuth2RefreshToken, operator); err != nil {
				return nil, err
			}
		}
		for _, item := range accessTokens {
			add(item.AccessToken)
		}
		for _, item := range accessTokens {
			add(item.RefreshToken)
		}
		for _, item := range refreshTokens {
			add(item.RefreshToken)
		}
	}
	return tokens, nil
}

// UncacheAfterCommit 提交后清理令牌缓存：失败重试一次，仍失败只记日志（账号变更已提交）。
func (s *Service) UncacheAfterCommit(tokens []string) {
	if len(tokens) == 0 {
		return
	}
	keys := make([]string, 0, len(tokens))
	for _, token := range tokens {
		keys = append(keys, redisKeyPrefix+token)
	}
	if err := s.redis.Del(context.Background(), keys...).Err(); err != nil {
		slog.Warn("清理账号的令牌缓存失败，重试一次", "count", len(keys), "error", err)
		if err := s.redis.Del(context.Background(), keys...).Err(); err != nil {
			slog.Error("账号变更已提交，清理令牌缓存失败", "count", len(keys), "error", err)
		}
	}
}

func refreshIDsOf(rows []model.OAuth2RefreshToken) []int64 {
	ids := make([]int64, 0, len(rows))
	for _, item := range rows {
		ids = append(ids, item.ID)
	}
	return ids
}

func distinctInOrder(ids []int64) []int64 {
	result := make([]int64, 0, len(ids))
	for _, id := range ids {
		if !slices.Contains(result, id) {
			result = append(result, id)
		}
	}
	return result
}
