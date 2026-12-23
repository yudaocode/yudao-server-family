package file

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"testing"

	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	"yudao-server-family/go/internal/infra/model"
)

var errUploadInsert = errors.New("注入的写入失败")

// TestSaveFileMatchesJava FileServiceImpl#createFile：DB 存储器先写内容再登记记录，不开事务；登记失败时内容留下，
// 写内容失败时不登记。写完内容后客户端断开，仍登记记录。配置已换成别的类型时，写完内容才报错，不登记。
func TestSaveFileMatchesJava(t *testing.T) {
	for _, c := range []struct {
		name, failOn string
		cancel       bool
		mismatched   bool
		want         []string
	}{
		{"成功", "", false, false, []string{"内容", "记录"}},
		{"写完内容后客户端断开", "", true, false, []string{"内容", "记录"}},
		{"登记失败", "记录", false, false, []string{"内容", "记录"}},
		{"写内容失败", "内容", false, false, []string{"内容"}},
		{"配置已换成别的类型", "", false, true, []string{"内容"}},
	} {
		t.Run(c.name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			store := &uploadStore{onInsert: func(kind string) error {
				if c.cancel {
					cancel()
				}
				if kind == c.failOn {
					return errUploadInsert
				}
				return nil
			}}
			sqlDB := sql.OpenDB(store)
			defer sqlDB.Close()
			gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{Conn: sqlDB, SkipInitializeWithVersion: true}),
				&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
			if err != nil {
				t.Fatal(err)
			}
			fileType := "text/plain"
			row := &model.File{Path: "x/a.txt", Type: &fileType}
			client := dbClient{db: gdb, configID: 1, domain: "http://a", mismatched: c.mismatched}
			err = NewService(gdb, NewConfigService(gdb)).saveFile(ctx, client, strings.NewReader("正文"), row, nil)
			if errors.Is(err, errUploadInsert) != (c.failOn != "") || (err != nil) != (c.failOn != "" || c.mismatched) {
				t.Errorf("错误不符：%v", err)
			}
			if !reflect.DeepEqual(store.events, c.want) {
				t.Errorf("执行顺序 %q，应为 %q", store.events, c.want)
			}
			if err == nil && row.URL != "http://a/admin-api/infra/file/1/get/x/a.txt" {
				t.Errorf("访问 URL 不符：%s", row.URL)
			}
		})
	}
}

// uploadStore 脚本化的 MySQL 驱动：events 依次记下事务、内容与记录的写入。
type uploadStore struct {
	onInsert func(kind string) error
	events   []string
}

func (s *uploadStore) Connect(context.Context) (driver.Conn, error) { return uploadConn{s}, nil }
func (s *uploadStore) Driver() driver.Driver                        { return nil }

type uploadConn struct{ s *uploadStore }

func (uploadConn) Prepare(string) (driver.Stmt, error) { return nil, errors.New("不支持预处理") }
func (uploadConn) Close() error                        { return nil }
func (c uploadConn) Begin() (driver.Tx, error) {
	c.s.events = append(c.s.events, "开事务")
	return deleteTx{}, nil
}

func (c uploadConn) ExecContext(_ context.Context, query string, _ []driver.NamedValue) (driver.Result, error) {
	kind := ""
	switch {
	case strings.HasPrefix(query, "INSERT INTO `"+model.TableFileContent+"`"):
		kind = "内容"
	case strings.HasPrefix(query, "INSERT INTO `"+model.TableFile+"`"):
		kind = "记录"
	default:
		return nil, fmt.Errorf("没有预期的语句：%s", query)
	}
	c.s.events = append(c.s.events, kind)
	return uploadInserted{}, c.s.onInsert(kind)
}

type uploadInserted struct{}

func (uploadInserted) LastInsertId() (int64, error) { return 7, nil }
func (uploadInserted) RowsAffected() (int64, error) { return 1, nil }
