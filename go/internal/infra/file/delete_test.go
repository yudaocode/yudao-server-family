package file

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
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
	deleteDBConfig      int64 = 1
	deleteLocalConfig   int64 = 2
	deleteMissingConfig int64 = 9
)

var errDeleteContent = errors.New("注入的删除失败")

// TestDeleteFileListMatchesJava FileServiceImpl#deleteFileList：逐个校验并删内容，全部成功后才删记录，不开事务。
func TestDeleteFileListMatchesJava(t *testing.T) {
	first, last := deleteRow(101, deleteDBConfig, "x/a.txt"), deleteRow(103, deleteDBConfig, "x/c.txt")
	noConfig := deleteRow(102, deleteDBConfig, "x/b.txt")
	noConfig.ConfigID = nil
	cases := []struct {
		name   string
		middle model.File
		failOn string
		check  func(error) bool
		want   []string
	}{
		{"路径不合法", deleteRow(102, deleteDBConfig, "../b.txt"), "", isPathInvalid, []string{"内容 x/a.txt"}},
		{"配置不存在", deleteRow(102, deleteMissingConfig, "x/b.txt"), "",
			func(err error) bool { return err != nil }, []string{"内容 x/a.txt"}},
		{"没有配置编号", noConfig, "", func(err error) bool { return errors.Is(err, errNoConfigID) }, []string{"内容 x/a.txt"}},
		{"删内容失败", deleteRow(102, deleteDBConfig, "x/b.txt"), "x/b.txt",
			func(err error) bool { return errors.Is(err, errDeleteContent) }, []string{"内容 x/a.txt", "内容 x/b.txt"}},
		{"全部成功", deleteRow(102, deleteDBConfig, "x/b.txt"), "", func(err error) bool { return err == nil },
			[]string{"内容 x/a.txt", "内容 x/b.txt", "内容 x/c.txt", "记录 [101 102 103 999] 删除人 5"}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			store := &deleteStore{files: []model.File{first, c.middle, last}, onContent: func(path string) error {
				if path == c.failOn {
					return errDeleteContent
				}
				return nil
			}}
			operator := int64(5)
			err := store.open(t).DeleteFileList(context.Background(), []int64{101, 102, 103, 999}, &operator)
			if !c.check(err) {
				t.Errorf("错误不符：%v", err)
			}
			if !reflect.DeepEqual(store.events, c.want) {
				t.Errorf("执行顺序 %q，应为 %q", store.events, c.want)
			}
		})
	}
}

// TestDeleteFileListLocalStops LOCAL：不合法的路径之前的磁盘文件已删，之后的保留，路径没有越出存储目录。
func TestDeleteFileListLocalStops(t *testing.T) {
	root := t.TempDir()
	store := &deleteStore{base: filepath.Join(root, "store"), files: []model.File{
		deleteRow(101, deleteLocalConfig, "a.txt"), deleteRow(102, deleteLocalConfig, "../b.txt"), deleteRow(103, deleteLocalConfig, "c.txt"),
	}}
	if err := os.Mkdir(store.base, 0o755); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"store/a.txt", "b.txt", "store/c.txt"} {
		if err := os.WriteFile(filepath.Join(root, name), []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := store.open(t).DeleteFileList(context.Background(), []int64{101, 102, 103}, nil); !isPathInvalid(err) {
		t.Errorf("错误不符：%v", err)
	}
	if got, want := entries(t, root), []string{"b.txt", "store/c.txt"}; !reflect.DeepEqual(got, want) {
		t.Errorf("剩余文件 %q，应为 %q", got, want)
	}
	if len(store.events) != 0 {
		t.Errorf("记录应保留：%q", store.events)
	}
}

// TestDeleteFileMatchesJava FileServiceImpl#deleteFile：先删内容再删记录，删内容失败时保留记录。
func TestDeleteFileMatchesJava(t *testing.T) {
	for _, fail := range []bool{false, true} {
		store := &deleteStore{files: []model.File{deleteRow(101, deleteDBConfig, "x/a.txt")}, onContent: func(string) error {
			if fail {
				return errDeleteContent
			}
			return nil
		}}
		want := []string{"内容 x/a.txt", "记录 [101] 删除人 <nil>"}
		if fail {
			want = want[:1]
		}
		if err := store.open(t).DeleteFile(context.Background(), 101, nil); errors.Is(err, errDeleteContent) != fail || (err != nil) != fail {
			t.Errorf("fail=%v 错误不符：%v", fail, err)
		}
		if !reflect.DeepEqual(store.events, want) {
			t.Errorf("fail=%v 执行顺序 %q，应为 %q", fail, store.events, want)
		}
	}
}

// TestDeleteFileListIgnoresCancel 删内容期间客户端断开，仍删完其余内容与记录，不停在内容已删而记录保留的状态。
func TestDeleteFileListIgnoresCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	store := &deleteStore{files: []model.File{deleteRow(101, deleteDBConfig, "x/a.txt"), deleteRow(102, deleteDBConfig, "x/b.txt")},
		onContent: func(string) error { cancel(); return nil }}
	if err := store.open(t).DeleteFileList(ctx, []int64{101, 102}, nil); err != nil {
		t.Fatal(err)
	}
	if want := []string{"内容 x/a.txt", "内容 x/b.txt", "记录 [101 102] 删除人 <nil>"}; !reflect.DeepEqual(store.events, want) {
		t.Errorf("执行顺序 %q，应为 %q", store.events, want)
	}
}

func isPathInvalid(err error) bool {
	var service *exception.ServiceError
	return errors.As(err, &service) && service.Code == enums.FilePathInvalid.Code
}

func deleteRow(id, configID int64, path string) model.File {
	return model.File{ID: id, ConfigID: &configID, Path: path}
}

// deleteStore 脚本化的 MySQL 驱动：按编号回答文件与配置的查询，events 依次记下事务、内容与记录的删除。configs 不为空时
// 由它回答配置的查询（编号、存储器、配置），键 0 是主配置。content 是内容表里每个路径的内容。
type deleteStore struct {
	files     []model.File
	configs   map[int64][]driver.Value
	base      string
	content   string
	onContent func(path string) error
	events    []string
}

func (s *deleteStore) open(t *testing.T) *Service {
	t.Helper()
	sqlDB := sql.OpenDB(s)
	t.Cleanup(func() { _ = sqlDB.Close() })
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{Conn: sqlDB, SkipInitializeWithVersion: true}),
		&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	return NewService(gdb, NewConfigService(gdb))
}

func (s *deleteStore) Connect(context.Context) (driver.Conn, error) { return deleteConn{s}, nil }
func (s *deleteStore) Driver() driver.Driver                        { return nil }

type deleteConn struct{ s *deleteStore }

func (deleteConn) Prepare(string) (driver.Stmt, error) { return nil, errors.New("不支持预处理") }
func (deleteConn) Close() error                        { return nil }
func (c deleteConn) Begin() (driver.Tx, error) {
	c.s.events = append(c.s.events, "开事务")
	return deleteTx{}, nil
}

type deleteTx struct{}

func (deleteTx) Commit() error   { return nil }
func (deleteTx) Rollback() error { return nil }

func (c deleteConn) QueryContext(_ context.Context, query string, args []driver.NamedValue) (driver.Rows, error) {
	asked := map[int64]bool{}
	for _, arg := range args {
		if id, ok := arg.Value.(int64); ok {
			asked[id] = true
		}
	}
	switch {
	case strings.Contains(query, "FROM `"+model.TableFile+"`"):
		rows := &deleteRows{columns: []string{"id", "config_id", "path"}}
		for _, file := range c.s.files {
			if asked[file.ID] {
				var configID driver.Value
				if file.ConfigID != nil {
					configID = *file.ConfigID
				}
				rows.values = append(rows.values, []driver.Value{file.ID, configID, file.Path})
			}
		}
		return rows, nil
	case strings.Contains(query, "FROM `"+model.TableFileContent+"`"):
		return &deleteRows{columns: []string{"id", "content"}, values: [][]driver.Value{{int64(1), []byte(c.s.content)}}}, nil
	case strings.Contains(query, "FROM `"+model.TableFileConfig+"`"):
		rows := &deleteRows{columns: []string{"id", "storage", "config"}}
		if c.s.configs != nil {
			var id int64
			if !strings.Contains(query, "master = ") {
				id = args[0].Value.(int64)
			}
			if row, ok := c.s.configs[id]; ok {
				rows.values = [][]driver.Value{row}
			}
			return rows, nil
		}
		switch args[0].Value {
		case deleteDBConfig:
			rows.values = [][]driver.Value{{deleteDBConfig, int64(1), `{"@class":"` + classPrefix + `db.DBFileClientConfig","domain":"http://a"}`}}
		case deleteLocalConfig:
			rows.values = [][]driver.Value{{deleteLocalConfig, int64(10),
				fmt.Sprintf(`{"@class":"%slocal.LocalFileClientConfig","basePath":%q,"domain":"http://a"}`, classPrefix, c.s.base)}}
		}
		return rows, nil
	}
	return nil, fmt.Errorf("没有预期的查询：%s", query)
}

func (c deleteConn) ExecContext(_ context.Context, query string, args []driver.NamedValue) (driver.Result, error) {
	switch {
	case strings.HasPrefix(query, "UPDATE `"+model.TableFileContent+"`"):
		path := args[len(args)-1].Value.(string)
		c.s.events = append(c.s.events, "内容 "+path)
		return driver.RowsAffected(1), c.s.onContent(path)
	case strings.HasPrefix(query, "UPDATE `"+model.TableFile+"`"):
		// SET 按列名排序：deleted、update_time、updater，之后是编号
		var ids []any
		for _, arg := range args[3:] {
			ids = append(ids, arg.Value)
		}
		c.s.events = append(c.s.events, fmt.Sprintf("记录 %v 删除人 %v", ids, args[2].Value))
		return driver.RowsAffected(int64(len(ids))), nil
	}
	return nil, fmt.Errorf("没有预期的语句：%s", query)
}

type deleteRows struct {
	columns []string
	values  [][]driver.Value
}

func (r *deleteRows) Columns() []string { return r.columns }
func (r *deleteRows) Close() error      { return nil }
func (r *deleteRows) Next(dest []driver.Value) error {
	if len(r.values) == 0 {
		return io.EOF
	}
	copy(dest, r.values[0])
	r.values = r.values[1:]
	return nil
}
