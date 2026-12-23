package file

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"reflect"
	"slices"
	"strings"
	"testing"

	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

const (
	masterConfigID int64 = 101
	otherConfigID  int64 = 102
)

// TestFileConfigMasterMatchesJava FileConfigServiceImpl 的切换主配置、单删、批删都先读后写，不加锁、写之前不再判断。
// 判断之后目标被并发删除、被并发设为主配置时，固定 Java 的真实 HTTP 都返回成功（output/opus56-nodejs/logs/java-live-public.log）。
func TestFileConfigMasterMatchesJava(t *testing.T) {
	ctx, operator := context.Background(), int64(7)
	update := func(id int64) func(*ConfigService) error {
		return func(s *ConfigService) error { return s.UpdateFileConfigMaster(ctx, &operator, id) }
	}
	remove := func(id int64) func(*ConfigService) error {
		return func(s *ConfigService) error { return s.DeleteFileConfig(ctx, id, &operator) }
	}
	removeList := func(ids ...int64) func(*ConfigService) error {
		return func(s *ConfigService) error { return s.DeleteFileConfigList(ctx, ids, &operator) }
	}
	deleted := func(s *configStore) { delete(s.rows, otherConfigID) }
	switched := func(s *configStore) { s.rows[masterConfigID].master, s.rows[otherConfigID].master = false, true }
	malformed := func(s *configStore) { s.rows[otherConfigID].config = "{" }
	switching := []string{"开事务", "UPDATE master=false []", "UPDATE master=true [102]"}

	cases := []struct {
		name       string
		before     func(*configStore) // 调用之前的数据
		concurrent func(*configStore) // 第一次读之后由别的事务提交
		call       func(*ConfigService) error
		code       int // 0 成功，-1 系统异常
		want       []string
	}{
		{"切换", nil, nil, update(otherConfigID), 0, switching},
		{"切换时目标被并发删除", nil, deleted, update(otherConfigID), 0, switching},
		{"切换到不存在的配置", nil, nil, update(999), enums.FileConfigNotExists.Code, nil},
		{"切换时配置解析失败", malformed, nil, update(otherConfigID), -1, nil},
		{"单删", nil, nil, remove(otherConfigID), 0, []string{"UPDATE deleted=1 [102]"}},
		{"单删时目标被并发设为主配置", nil, switched, remove(otherConfigID), 0, []string{"UPDATE deleted=1 [102]"}},
		{"单删主配置", nil, nil, remove(masterConfigID), enums.FileConfigDeleteFailMaster.Code, nil},
		{"单删不存在的配置", nil, nil, remove(999), enums.FileConfigNotExists.Code, nil},
		{"单删时配置解析失败", malformed, nil, remove(otherConfigID), -1, nil},
		{"批删忽略不存在的编号", nil, nil, removeList(otherConfigID, 999), 0, []string{"UPDATE deleted=1 [102 999]"}},
		{"批删时目标被并发设为主配置", nil, switched, removeList(otherConfigID), 0, []string{"UPDATE deleted=1 [102]"}},
		{"批删含主配置", nil, nil, removeList(otherConfigID, masterConfigID), enums.FileConfigDeleteFailMaster.Code, nil},
		{"批删时配置解析失败", malformed, nil, removeList(otherConfigID), -1, nil},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			store := &configStore{concurrent: c.concurrent, rows: map[int64]*configState{masterConfigID: {master: true, config: dbConfigText}, otherConfigID: {config: dbConfigText}}}
			if c.before != nil {
				c.before(store)
			}
			code, err := 0, c.call(store.open(t))
			if err != nil {
				code = -1
				var service *exception.ServiceError
				if errors.As(err, &service) {
					code = service.Code
				}
			}
			if code != c.code {
				t.Errorf("返回 %d（%v），应为 %d", code, err, c.code)
			}
			if !reflect.DeepEqual(store.events, c.want) {
				t.Errorf("执行的语句 %q，应为 %q", store.events, c.want)
			}
		})
	}
}

const dbConfigText = `{"@class":"` + classPrefix + `db.DBFileClientConfig","domain":"http://a"}`

// configStore 脚本化的 MySQL 驱动，按编号回答文件配置的查询，events 依次记下加锁的查询、事务与更新。concurrent 模拟别的事务：
// 普通查询先取数据，它随后提交；加锁的查询等它提交后才取数据。
type configStore struct {
	rows       map[int64]*configState
	concurrent func(*configStore)
	events     []string
}

type configState struct {
	master bool
	config string
}

func (s *configStore) open(t *testing.T) *ConfigService {
	t.Helper()
	sqlDB := sql.OpenDB(s)
	t.Cleanup(func() { _ = sqlDB.Close() })
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{Conn: sqlDB, SkipInitializeWithVersion: true}),
		&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	return NewConfigService(gdb)
}

func (s *configStore) commitConcurrent() {
	if s.concurrent != nil {
		s.concurrent(s)
		s.concurrent = nil
	}
}

func (s *configStore) Connect(context.Context) (driver.Conn, error) { return configConn{s}, nil }
func (s *configStore) Driver() driver.Driver                        { return nil }

type configConn struct{ s *configStore }

func (configConn) Prepare(string) (driver.Stmt, error) { return nil, errors.New("不支持预处理") }
func (configConn) Close() error                        { return nil }
func (configConn) Begin() (driver.Tx, error)           { return nil, errors.New("应走 BeginTx") }
func (c configConn) BeginTx(context.Context, driver.TxOptions) (driver.Tx, error) {
	c.s.events = append(c.s.events, "开事务")
	return deleteTx{}, nil
}

func (c configConn) QueryContext(_ context.Context, query string, args []driver.NamedValue) (driver.Rows, error) {
	locking := strings.Contains(query, "FOR UPDATE")
	if locking {
		c.s.events = append(c.s.events, "加锁查询")
		c.s.commitConcurrent()
	}
	rows := &deleteRows{columns: []string{"id", "storage", "master", "config"}}
	for _, id := range []int64{masterConfigID, otherConfigID} {
		asked := locking || slices.ContainsFunc(args, func(arg driver.NamedValue) bool { return arg.Value == id })
		if row, ok := c.s.rows[id]; ok && asked {
			rows.values = append(rows.values, []driver.Value{id, int64(enums.FileStorageDB), row.master, row.config})
		}
	}
	if !locking {
		c.s.commitConcurrent()
	}
	return rows, nil
}

func (c configConn) ExecContext(_ context.Context, query string, args []driver.NamedValue) (driver.Result, error) {
	column := "master"
	if strings.Contains(query, "SET `deleted`=") {
		column = "deleted"
	}
	if !strings.HasPrefix(query, "UPDATE `"+model.TableFileConfig+"` SET `"+column+"`=") {
		return nil, fmt.Errorf("没有预期的语句：%s", query)
	}
	// SET 按列名排序：deleted 或 master、update_time、updater，之后是编号
	ids := []any{}
	for _, arg := range args[3:] {
		ids = append(ids, arg.Value)
	}
	c.s.events = append(c.s.events, fmt.Sprintf("UPDATE %s=%v %v", column, args[0].Value, ids))
	return driver.RowsAffected(1), nil
}
