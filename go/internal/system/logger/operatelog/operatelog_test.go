package operatelog

import (
	"context"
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
