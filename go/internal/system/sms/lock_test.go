package sms

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"

	"github.com/go-sql-driver/mysql"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db/dbtest"
	"yudao-server-family/go/internal/system/enums"
)

// 签发验证码：OceanBase 上先占行锁再查最新一条，等锁超时按发送过快。
func TestSendLocksOceanBaseRow(t *testing.T) {
	send := func(fake *dbtest.OceanBase) error {
		_, err := (&Service{db: fake.Open(t)}).createSmsCode(context.Background(), nil, 1, "13800000000", 21, "127.0.0.1")
		return err
	}
	fake := &dbtest.OceanBase{}
	if err := send(fake); err == nil {
		t.Fatal("假库不支持查询，应返回错误")
	}
	got := fake.Statements()
	want := []string{"INSERT INTO system_sms_code (id, mobile, code, create_ip, scene, today_index, used) VALUES (?, '0', '0', '0', '0', '0', '0')",
		"DELETE FROM system_sms_code WHERE id = ?"}
	if len(got) != 3 || !slices.Equal(got[:2], want) || !strings.HasPrefix(got[2], "SELECT * FROM `system_sms_code`") {
		t.Fatalf("执行了 %q", got)
	}

	var serviceErr *exception.ServiceError
	if err := send(&dbtest.OceanBase{InsertErr: &mysql.MySQLError{Number: 1205}}); !errors.As(err, &serviceErr) || serviceErr.Code != enums.SmsCodeSendTooFast.Code {
		t.Fatalf("等锁超时返回 %v，应为发送过快", err)
	}
}
