package operatelog

import (
	"context"
	"errors"
	"strings"
	"testing"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/db/dbtest"
	frameworklog "yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/system/model"
)

// 操作日志的 creator、updater 是操作人（Java 实跑：output/opus56-go/oplog-probe）。
func TestCreateOperateLogsWritesOperator(t *testing.T) {
	gdb := dbtest.WithIDs(t)
	var rows []model.OperateLog
	if err := gdb.Callback().Create().Replace("gorm:create", func(tx *gorm.DB) {
		rows = append(rows, *tx.Statement.Dest.(*model.OperateLog))
	}); err != nil {
		t.Fatal(err)
	}
	err := NewService(gdb).CreateOperateLogs(context.Background(), 1, frameworklog.Request{UserID: 7, UserType: 2},
		[]frameworklog.Record{{Type: "SYSTEM 角色", SubType: "创建角色", BizID: 1, Action: "a"}})
	if err != nil || len(rows) != 1 {
		t.Fatalf("写入 %d 行，%v", len(rows), err)
	}
	if creator, updater := str.Value(rows[0].Creator), str.Value(rows[0].Updater); creator != "7" || updater != "7" {
		t.Errorf("creator=%q updater=%q，应为操作人 7", creator, updater)
	}
}

// 超出列宽的内容原样写库，由数据库拒绝；一条失败不影响后面的（Java 9be291b8 实跑：User-Agent 为 513 个字符时业务成功、没有日志）。
func TestCreateOperateLogsKeepsOverlong(t *testing.T) {
	gdb := dbtest.WithIDs(t)
	tooLong := errors.New("超出列宽")
	var rows []model.OperateLog
	if err := gdb.Callback().Create().Replace("gorm:create", func(tx *gorm.DB) {
		rows = append(rows, *tx.Statement.Dest.(*model.OperateLog))
		if len(rows) == 1 {
			_ = tx.AddError(tooLong)
		}
	}); err != nil {
		t.Fatal(err)
	}
	text := strings.Repeat("中", 2001)
	err := NewService(gdb).CreateOperateLogs(context.Background(), 1,
		frameworklog.Request{UserID: 7, UserType: 2, URL: text, UserIP: text, UserAgent: text},
		[]frameworklog.Record{{Action: text, Extra: text}, {Action: "b"}})
	if !errors.Is(err, tooLong) || len(rows) != 2 {
		t.Errorf("写入 %d 行，返回 %v，应写两行并返回第一行的错误", len(rows), err)
	}
	for name, value := range map[string]string{"action": rows[0].Action, "extra": rows[0].Extra, "request_url": str.Value(rows[0].RequestURL),
		"user_ip": str.Value(rows[0].UserIP), "user_agent": str.Value(rows[0].UserAgent)} {
		if value != text {
			t.Errorf("%s 被截成 %d 个字符", name, len([]rune(value)))
		}
	}
}
