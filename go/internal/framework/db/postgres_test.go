package db

import (
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgtype"
)

func TestOpenPostgresErrorsDoNotLeakCredentials(t *testing.T) {
	for _, rawURL := range []string{
		"postgres://u:" + syntheticSecret + "@127.0.0.1:1/db",
		"postgresql://u:" + syntheticSecret + "@127.0.0.1:1/db",
		"postgres://u:" + syntheticSecret + "@127.0.0.1:5432/",
		"postgres://u:" + syntheticSecret + "@[::1/db",
	} {
		gdb, err := Open(rawURL, time.UTC, DefaultMaxOpenConns)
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

// timestamp（不带时区）按服务时区的墙上时间写入与读取，与写入值自身的时区无关。
func TestTimestampUsesServerLocation(t *testing.T) {
	loc := time.FixedZone("UTC+8", 8*3600)
	m := pgtype.NewMap()
	RegisterTimestamp(m, loc)
	instant := time.Date(2026, 1, 2, 3, 4, 5, 600000000, time.UTC)
	for _, value := range []any{instant, &instant, instant.In(time.FixedZone("UTC-5", -5*3600))} {
		for _, format := range []int16{pgtype.TextFormatCode, pgtype.BinaryFormatCode} {
			buf, err := m.Encode(pgtype.TimestampOID, format, value, nil)
			if err != nil {
				t.Fatalf("编码 %T：%v", value, err)
			}
			var got time.Time
			if err := m.Scan(pgtype.TimestampOID, format, buf, &got); err != nil {
				t.Fatalf("读取：%v", err)
			}
			if got.Location() != loc || !got.Equal(instant) {
				t.Errorf("%T（格式 %d）读回 %v，期望 %v", value, format, got, instant.In(loc))
			}
			if format == pgtype.TextFormatCode && string(buf) != "2026-01-02 11:04:05.6" {
				t.Errorf("文本格式写成 %q", buf)
			}
		}
	}
	var nilTime *time.Time
	if buf, err := m.Encode(pgtype.TimestampOID, pgtype.BinaryFormatCode, nilTime, nil); err != nil || buf != nil {
		t.Errorf("nil 应写 NULL：%v %v", buf, err)
	}
}
