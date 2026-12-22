package client

import (
	"context"
	"errors"
	"testing"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/db/dbtest"
)

// OAuth2ClientMapper#selectByClientId 是 selectOne：多行时按系统异常，登录、刷新都失败。
func TestValidOAuthClientRejectsDuplicateRows(t *testing.T) {
	if _, err := NewService(dbtest.WithIDs(t, 1, 2)).ValidOAuthClient(context.Background(), "default"); !errors.Is(err, db.ErrTooManyResults) {
		t.Errorf("多行应按系统异常，得到 %v", err)
	}
	if found, err := NewService(dbtest.WithIDs(t, 1)).ValidOAuthClient(context.Background(), "default"); err != nil || found.ID != 1 {
		t.Errorf("只有一行时应返回这一行，得到 %v %v", found, err)
	}
}
