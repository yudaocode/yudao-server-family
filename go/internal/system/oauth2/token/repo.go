package token

import (
	"context"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/model"
)

// 两张令牌表都带 tenant_id。按令牌值全局识别时用 globalLookup，依据是 Java
// OAuth2AccessTokenMapper#selectByAccessToken、OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore。
var globalLookup = tenant.Ignore("按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore")

type repo struct{}

func refreshQuery(ctx context.Context, tx *gorm.DB, scope tenant.Scope) *gorm.DB {
	return db.NotDeleted(scope.Table(tx.WithContext(ctx), model.TableOAuth2RefreshToken), model.TableOAuth2RefreshToken)
}

func accessQuery(ctx context.Context, tx *gorm.DB, scope tenant.Scope) *gorm.DB {
	return db.NotDeleted(scope.Table(tx.WithContext(ctx), model.TableOAuth2AccessToken), model.TableOAuth2AccessToken)
}

func forUpdate(query *gorm.DB) *gorm.DB {
	return query.Clauses(clause.Locking{Strength: clause.LockingStrengthUpdate})
}

// selectRefreshToken 按刷新令牌值查找；lock 时加排他锁。
func (repo) selectRefreshToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, token string, lock bool) (*model.OAuth2RefreshToken, error) {
	query := refreshQuery(ctx, tx, scope).Where("refresh_token = ?", token).Order("id").Limit(1)
	if lock {
		query = forUpdate(query)
	}
	var rows []model.OAuth2RefreshToken
	if err := query.Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// selectAccessToken 按访问令牌值查找。
func (repo) selectAccessToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, token string) (*model.OAuth2AccessToken, error) {
	var rows []model.OAuth2AccessToken
	if err := accessQuery(ctx, tx, scope).Where("access_token = ?", token).Order("id").Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// selectAccessTokensByRefreshTokenForUpdate 加锁读取同一刷新令牌下的访问令牌（当前读，能看到刚提交的令牌）。
func (repo) selectAccessTokensByRefreshTokenForUpdate(ctx context.Context, tx *gorm.DB, scope tenant.Scope, refreshToken string) ([]model.OAuth2AccessToken, error) {
	var rows []model.OAuth2AccessToken
	err := forUpdate(accessQuery(ctx, tx, scope).Where("refresh_token = ?", refreshToken).Order("id")).Find(&rows).Error
	return rows, err
}

// existsAccessToken 令牌行是否仍在（未删除）。
func (repo) existsAccessToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64) (bool, error) {
	var ids []int64
	err := accessQuery(ctx, tx, scope).Where("id = ?", id).Limit(1).Pluck("id", &ids).Error
	return len(ids) > 0, err
}

// insertRefreshToken 插入刷新令牌；operator 为本次请求的登录用户（DefaultDBFieldHandler 填 creator、updater），
// 匿名请求为 nil，两列取库默认值。
func (repo) insertRefreshToken(ctx context.Context, tx *gorm.DB, row *model.OAuth2RefreshToken, operator *int64) error {
	return db.InsertRowFilled(tx.WithContext(ctx), model.TableOAuth2RefreshToken, row, operator)
}

// insertAccessToken 插入访问令牌，审计字段同 insertRefreshToken。
func (repo) insertAccessToken(ctx context.Context, tx *gorm.DB, row *model.OAuth2AccessToken, operator *int64) error {
	return db.InsertRowFilled(tx.WithContext(ctx), model.TableOAuth2AccessToken, row, operator)
}

// deleteAccessTokenByID OAuth2AccessTokenMapper#deleteById：逻辑删除一条访问令牌并填充 updater（operator，匿名为 NULL）与
// update_time，返回是否由本次删除。
func (repo) deleteAccessTokenByID(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64, operator *int64) (bool, error) {
	rows, err := db.MarkDeletedBy(scope.Table(tx.WithContext(ctx), model.TableOAuth2AccessToken).Where("id = ?", id), model.TableOAuth2AccessToken, operator)
	return rows > 0, err
}

// deleteRefreshTokenByID OAuth2RefreshTokenMapper#deleteById（刷新令牌过期时）：填充同 deleteAccessTokenByID。
func (repo) deleteRefreshTokenByID(ctx context.Context, tx *gorm.DB, scope tenant.Scope, id int64, operator *int64) (bool, error) {
	rows, err := db.MarkDeletedBy(scope.Table(tx.WithContext(ctx), model.TableOAuth2RefreshToken).Where("id = ?", id), model.TableOAuth2RefreshToken, operator)
	return rows > 0, err
}

// deleteRefreshToken OAuth2RefreshTokenMapper#deleteByRefreshToken（登出）：delete(Wrapper) 不填充审计列，只改 deleted
// （MySQL 的 update_time 由列的 ON UPDATE 按库时区写入），返回是否由本次删除。
func (repo) deleteRefreshToken(ctx context.Context, tx *gorm.DB, scope tenant.Scope, token string) (bool, error) {
	rows, err := db.MarkDeleted(scope.Table(tx.WithContext(ctx), model.TableOAuth2RefreshToken).Where("refresh_token = ?", token), model.TableOAuth2RefreshToken)
	return rows > 0, err
}
