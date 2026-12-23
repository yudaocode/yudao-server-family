package social

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"io"
	"slices"
	"strings"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/social/provider"
)

// SocialClientMapper#selectBySocialTypeAndUserType 是 selectOne：一行时按编号判断重复，多行时按系统异常。
func TestValidateClientUniqueRejectsDuplicateRows(t *testing.T) {
	self := int64(1)
	check := func(id *int64, ids ...int64) error {
		return (&Service{db: dbtest.WithIDs(t, ids...)}).validateClientUnique(context.Background(), tenant.Of(1), id, 2, 10)
	}
	if err := check(&self, 1, 2); !errors.Is(err, db.ErrTooManyResults) {
		t.Errorf("多行应按系统异常，得到 %v", err)
	}
	if err := check(&self, 1); err != nil {
		t.Errorf("只有自己一行时应通过，得到 %v", err)
	}
	var service *exception.ServiceError
	if err := check(nil, 2); !errors.As(err, &service) || service.Code != enums.SocialClientUnique.Code {
		t.Errorf("另有一行时应报客户端已存在，得到 %v", err)
	}
}

// SocialUserMapper#selectByTypeAndOpenid 是 selectFirstOne：同一身份有两行时取第一行，保存只更新它，解绑照常，都不报错。
func TestDuplicateSocialUserTakesFirstRow(t *testing.T) {
	ctx, ts := context.Background(), tenant.Of(7)
	open := func() (*Service, *identityStore) {
		store := &identityStore{ids: []int64{11, 12}}
		pool := sql.OpenDB(store)
		t.Cleanup(func() { _ = pool.Close() })
		gdb, err := gorm.Open(mysql.New(mysql.Config{Conn: pool, SkipInitializeWithVersion: true}),
			&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
		if err != nil {
			t.Fatal(err)
		}
		return &Service{db: gdb}, store
	}

	service, store := open()
	saved, err := service.saveSocialUser(ctx, service.db, ts, provider.SocialTypeDingTalk, &provider.AuthUser{UUID: "same"}, nil)
	if err != nil || saved.ID != 11 {
		t.Fatalf("保存应取第一行，得到 %+v、%v", saved, err)
	}
	if len(store.writes) != 1 || !strings.HasPrefix(store.writes[0].query, "UPDATE `system_social_user` ") ||
		!slices.Contains(store.writes[0].args, driver.Value(int64(11))) {
		t.Errorf("应只更新第一行，得到 %+v", store.writes)
	}

	service, store = open()
	if err := service.UnbindSocialUser(ctx, ts, 5, 2, ptr(provider.SocialTypeDingTalk), ptr("same")); err != nil {
		t.Fatalf("解绑应成功，得到 %v", err)
	}
	if len(store.writes) != 1 || !strings.HasPrefix(store.writes[0].query, "UPDATE `system_social_user_bind` ") {
		t.Errorf("应只删除绑定，得到 %+v", store.writes)
	}
}

// identityStore 假库：按编号查时返回该行，其它查询返回全部行；记下写入语句。
type identityStore struct {
	ids    []int64
	writes []identityWrite
}

type identityWrite struct {
	query string
	args  []driver.Value
}

func (s *identityStore) Connect(context.Context) (driver.Conn, error) { return identityConn{s}, nil }
func (s *identityStore) Driver() driver.Driver                        { return nil }

type identityConn struct{ store *identityStore }

var errIdentityUnsupported = errors.New("假库不支持预编译与事务")

func (identityConn) Prepare(string) (driver.Stmt, error) { return nil, errIdentityUnsupported }
func (identityConn) Close() error                        { return nil }
func (identityConn) Begin() (driver.Tx, error)           { return nil, errIdentityUnsupported }

func (c identityConn) QueryContext(_ context.Context, _ string, args []driver.NamedValue) (driver.Rows, error) {
	for _, arg := range args {
		if id, ok := arg.Value.(int64); ok && slices.Contains(c.store.ids, id) {
			return &identityRows{id}, nil
		}
	}
	rows := identityRows(slices.Clone(c.store.ids))
	return &rows, nil
}

func (c identityConn) ExecContext(_ context.Context, query string, args []driver.NamedValue) (driver.Result, error) {
	write := identityWrite{query: query}
	for _, arg := range args {
		write.args = append(write.args, arg.Value)
	}
	c.store.writes = append(c.store.writes, write)
	return driver.RowsAffected(1), nil
}

type identityRows []int64

func (*identityRows) Columns() []string { return []string{"id", "type"} }
func (*identityRows) Close() error      { return nil }
func (r *identityRows) Next(dest []driver.Value) error {
	if len(*r) == 0 {
		return io.EOF
	}
	dest[0], dest[1], *r = (*r)[0], int64(provider.SocialTypeDingTalk), (*r)[1:]
	return nil
}
