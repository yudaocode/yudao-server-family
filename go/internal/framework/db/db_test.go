package db

import (
	"strings"
	"testing"
	"time"
)

// 合成的连接串：密码只用于检查错误里不会出现，不对应任何真实服务。
const syntheticSecret = "synthetic-Secret-9c1e"

func TestOpenMySQLErrorsDoNotLeakCredentials(t *testing.T) {
	for _, rawURL := range []string{
		"mysql://u:" + syntheticSecret + "@127.0.0.1:notaport/db",
		"postgres://u:" + syntheticSecret + "@127.0.0.1:5432/db",
		"mysql://u:" + syntheticSecret + "@127.0.0.1:3306/",
		"mysql://u:" + syntheticSecret + "@[::1/db",
		// 端口 1 拒绝连接：驱动的连接错误同样不能带密码
		"mysql://u:" + syntheticSecret + "@127.0.0.1:1/db",
	} {
		gdb, err := OpenMySQL(rawURL, time.UTC, DefaultMaxOpenConns)
		if err == nil {
			if sqlDB, e := gdb.DB(); e == nil {
				_ = sqlDB.Close()
			}
			t.Fatalf("%s 应失败", strings.ReplaceAll(rawURL, syntheticSecret, "***"))
		}
		if strings.Contains(err.Error(), syntheticSecret) {
			t.Errorf("错误信息泄露了密码: %v", strings.ReplaceAll(err.Error(), syntheticSecret, "***"))
		}
	}
}
