package user

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"io"
	"slices"
	"strings"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/post"
)

// 修改用户不带编号，每种请求发两次：先查重；岗位写入 user_id 为 0 的行，重复请求再插一遍；昵称、头像任一非 null 时按系统异常，
// 岗位一起回滚。Java 9be291b8 实跑过这些组合（H2，直接调用服务）。
func TestUpdateUserWithoutID(t *testing.T) {
	text, posts := "nobody", []int64{2, 1}
	once := [][2]int64{{0, 1}, {0, 2}}
	twice := slices.Concat(once, once)
	for _, c := range []struct {
		name            string
		req             UserSaveReqVO
		taken           bool
		result          string
		inserted, saved [][2]int64
	}{
		{"都没有", UserSaveReqVO{}, false, "成功", nil, nil},
		{"空岗位", UserSaveReqVO{PostIDs: []int64{}}, false, "成功", nil, nil},
		{"只带岗位", UserSaveReqVO{PostIDs: posts}, false, "成功", twice, twice},
		{"带昵称", UserSaveReqVO{Nickname: &text}, false, "系统异常", nil, nil},
		{"带头像", UserSaveReqVO{Avatar: &text}, false, "系统异常", nil, nil},
		{"岗位加昵称", UserSaveReqVO{PostIDs: posts, Nickname: &text}, false, "系统异常", twice, nil},
		{"岗位加头像", UserSaveReqVO{PostIDs: posts, Avatar: &text}, false, "系统异常", twice, nil},
		{"账号已占用", UserSaveReqVO{PostIDs: posts, Nickname: &text}, true, "账号已存在", nil, nil},
	} {
		t.Run(c.name, func(t *testing.T) {
			store := &userStore{taken: c.taken}
			pool := sql.OpenDB(store)
			defer pool.Close()
			gdb, err := gorm.Open(mysql.New(mysql.Config{Conn: pool, SkipInitializeWithVersion: true}),
				&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
			if err != nil {
				t.Fatal(err)
			}
			service := &Service{db: gdb, deps: Deps{Posts: post.NewService(gdb)}}
			c.req.Username = &text
			for range 2 {
				err := service.UpdateUser(context.Background(), operatelog.Request{}, tenant.Of(1), validateIgnore, &c.req)
				result := "成功"
				var business *exception.ServiceError
				switch {
				case errors.Is(err, errUserIDNull):
					result = "系统异常"
				case errors.As(err, &business) && business.Code == enums.UserUsernameExists.Code:
					result = "账号已存在"
				case err != nil:
					result = err.Error()
				}
				if result != c.result {
					t.Errorf("得到 %s，应为 %s", result, c.result)
				}
			}
			if !slices.Equal(store.inserted, c.inserted) {
				t.Errorf("执行过的插入 %v，应为 %v", store.inserted, c.inserted)
			}
			if !slices.Equal(store.saved, c.saved) {
				t.Errorf("提交后留下 %v，应为 %v", store.saved, c.saved)
			}
		})
	}
}

// 唯一性校验按 StrUtil.isBlank 跳过空白：U+FEFF 算空白，U+0085 不算。
func TestValidateUniqueBlank(t *testing.T) {
	for value, skipped := range map[string]bool{"\ufeff": true, "\u0085": false} {
		gdb := dbtest.WithIDs(t, 1)
		err := (&Service{db: gdb}).validateUnique(context.Background(), gdb, tenant.Of(1), validateIgnore, nil, "mobile", &value,
			enums.UserMobileExists)
		if (err == nil) != skipped {
			t.Errorf("%q 跳过应为 %v，得到 %v", value, skipped, err)
		}
	}
}

// userStore 脚本化的 MySQL 驱动：taken 为真时账号已被 9 号用户占用；1、2 号岗位开启；插入的用户岗位（user_id、post_id）
// 提交后才进 saved，回滚就丢弃。
type userStore struct {
	taken                    bool
	inserted, pending, saved [][2]int64
}

func (s *userStore) Connect(context.Context) (driver.Conn, error) { return userConn{s}, nil }
func (s *userStore) Driver() driver.Driver                        { return nil }

type userConn struct{ s *userStore }

func (userConn) Prepare(string) (driver.Stmt, error) { return nil, errors.New("不支持预处理") }
func (userConn) Close() error                        { return nil }
func (c userConn) Begin() (driver.Tx, error)         { return userTx(c), nil }

func (c userConn) QueryContext(_ context.Context, query string, _ []driver.NamedValue) (driver.Rows, error) {
	switch {
	case strings.Contains(query, "FROM `"+model.TableUserPost+"`"):
		found := &userRows{column: "post_id"}
		for _, row := range c.s.saved {
			found.values = append(found.values, row[1])
		}
		return found, nil
	case strings.Contains(query, "FROM `"+model.TablePost+"`"):
		return &userRows{column: "id", values: []int64{1, 2}}, nil
	case strings.Contains(query, "FROM `"+model.TableUsers+"`"):
		if c.s.taken {
			return &userRows{column: "id", values: []int64{9}}, nil
		}
		return &userRows{column: "id"}, nil
	}
	return nil, fmt.Errorf("没有预期的查询：%s", query)
}

func (c userConn) ExecContext(_ context.Context, query string, args []driver.NamedValue) (driver.Result, error) {
	rest, ok := strings.CutPrefix(query, "INSERT INTO `"+model.TableUserPost+"` (")
	if !ok {
		return nil, fmt.Errorf("没有预期的写入：%s", query)
	}
	list, _, _ := strings.Cut(rest, ")")
	columns := strings.Split(list, ",")
	var row [2]int64
	for i, name := range []string{"`user_id`", "`post_id`"} {
		at := slices.Index(columns, name)
		if at < 0 {
			return nil, fmt.Errorf("插入缺少 %s：%s", name, query)
		}
		row[i] = args[at].Value.(int64)
	}
	c.s.inserted = append(c.s.inserted, row)
	c.s.pending = append(c.s.pending, row)
	return userInserted{}, nil
}

type userInserted struct{}

func (userInserted) LastInsertId() (int64, error) { return 7, nil }
func (userInserted) RowsAffected() (int64, error) { return 1, nil }

type userTx userConn

func (t userTx) Commit() error {
	t.s.saved = append(t.s.saved, t.s.pending...)
	t.s.pending = nil
	return nil
}

func (t userTx) Rollback() error {
	t.s.pending = nil
	return nil
}

type userRows struct {
	column string
	values []int64
}

func (r *userRows) Columns() []string { return []string{r.column} }
func (r *userRows) Close() error      { return nil }
func (r *userRows) Next(dest []driver.Value) error {
	if len(r.values) == 0 {
		return io.EOF
	}
	dest[0], r.values = r.values[0], r.values[1:]
	return nil
}
