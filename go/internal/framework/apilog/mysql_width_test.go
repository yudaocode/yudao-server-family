package apilog

import (
	"context"
	"database/sql"
	"os"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// TestBoundMatchesMySQL 在真实 MySQL（strict 模式）上核对 boundChars、boundBytes：原值与有界副本写入同类型的列，
// 结果相同（写入的值一样，或者都被拒）。只在设置 YUDAO_TEST_MYSQL_URL（mysql://用户:密码@主机:端口/库名，指向
// 专门为测试启动的库）时运行；只建本连接的临时表，不碰已有的表。
func TestBoundMatchesMySQL(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_MYSQL_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL")
	}
	gdb, err := db.OpenMySQL(rawURL, time.Local, 1)
	if err != nil {
		t.Fatal(err)
	}
	sqlDB, err := gdb.DB()
	if err != nil {
		t.Fatal(err)
	}
	defer sqlDB.Close()
	ctx := context.Background()
	conn, err := sqlDB.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()

	var version, mode string
	if err := conn.QueryRowContext(ctx, "SELECT VERSION(), @@SESSION.sql_mode").Scan(&version, &mode); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(mode, "STRICT_TRANS_TABLES") {
		t.Fatalf("MySQL %s 的 sql_mode 不是 strict：%s", version, mode)
	}
	t.Logf("MySQL %s sql_mode=%s", version, mode)
	if _, err := conn.ExecContext(ctx, "CREATE TEMPORARY TABLE apilog_width (id bigint NOT NULL AUTO_INCREMENT PRIMARY KEY, "+
		"v varchar(3) NULL, x text NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"); err != nil {
		t.Fatal(err)
	}

	write := func(column, value string) (stored string, warnings int, err error) {
		result, err := conn.ExecContext(ctx, "INSERT INTO apilog_width ("+column+") VALUES (?)", value)
		if err != nil {
			return "", 0, err
		}
		if err := conn.QueryRowContext(ctx, "SELECT @@warning_count").Scan(&warnings); err != nil {
			t.Fatal(err)
		}
		id, _ := result.LastInsertId()
		var got sql.NullString
		if err := conn.QueryRowContext(ctx, "SELECT "+column+" FROM apilog_width WHERE id = ?", id).Scan(&got); err != nil {
			t.Fatal(err)
		}
		return got.String, warnings, nil
	}
	check := func(column, raw, bounded string) {
		t.Helper()
		rawStored, rawWarnings, rawErr := write(column, raw)
		boundStored, _, boundErr := write(column, bounded)
		label := raw
		if len(label) > 20 {
			label = "…" + label[len(label)-12:]
		}
		switch {
		case (rawErr == nil) != (boundErr == nil):
			t.Errorf("%s %q：原值 err=%v，有界副本 err=%v", column, label, rawErr, boundErr)
		case rawErr == nil && rawStored != boundStored:
			t.Errorf("%s %q：原值写入 %q，有界副本写入 %q", column, label, rawStored, boundStored)
		default:
			t.Logf("%s %q：写入=%t 告警=%d", column, label, rawErr == nil, rawWarnings)
		}
	}
	padding := strings.Repeat("p", textColumnBytes-6)
	for _, item := range boundCases {
		check("v", item.raw, boundChars(item.raw, 3))
		check("x", padding+item.raw, boundBytes(padding+item.raw, textColumnBytes))
	}
}
