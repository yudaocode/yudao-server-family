package datasource

import (
	"context"
	"net/url"
	"reflect"
	"testing"
	"time"
)

func TestParseJDBCURL(t *testing.T) {
	cases := []struct {
		raw   string
		kind  string
		hosts []jdbcHost
		db    string
	}{
		{"jdbc:mysql://127.0.0.1:3306/ruoyi-vue-pro?useSSL=false&serverTimezone=Asia/Shanghai", "mysql",
			[]jdbcHost{{"127.0.0.1", 3306}}, "ruoyi-vue-pro"},
		{"jdbc:mysql://db.example/yudao", "mysql", []jdbcHost{{"db.example", 3306}}, "yudao"},
		{"jdbc:mysql://", "mysql", []jdbcHost{{"localhost", 3306}}, ""},
		{"jdbc:mysql://h1:3307,h2/x", "mysql", []jdbcHost{{"h1", 3307}, {"h2", 3306}}, "x"},
		{"jdbc:mysql://[::1]:3310/x%20y", "mysql", []jdbcHost{{"::1", 3310}}, "x y"},
		{"jdbc:postgresql://127.0.0.1/yudao?sslmode=disable&currentSchema=s1", "postgresql",
			[]jdbcHost{{"127.0.0.1", 5432}}, "yudao"},
		{"jdbc:postgresql://[::1]/", "postgresql", []jdbcHost{{"::1", 5432}}, ""},
		{"jdbc:opengauss://h1,h2:15400/yudao?currentSchema=s1", "postgresql", []jdbcHost{{"h1", 5432}, {"h2", 15400}}, "yudao"},
		{"jdbc:kingbase8://h/yudao", "postgresql", []jdbcHost{{"h", 54321}}, "yudao"},
		{"jdbc:sqlserver://127.0.0.1:1434;DatabaseName=ruoyi-vue-pro;SelectMethod=cursor;encrypt=false", "sqlserver",
			[]jdbcHost{{"127.0.0.1", 1434}}, "ruoyi-vue-pro"},
		{"jdbc:sqlserver://h", "sqlserver", []jdbcHost{{"h", 1433}}, ""},
		{"jdbc:sqlserver://;serverName=db.example;portNumber=1435;databaseName=x", "sqlserver", []jdbcHost{{"db.example", 1435}}, "x"},
		{"jdbc:sqlserver://h:1434;server=h2;port=1436;databaseName=x;database=y", "sqlserver", []jdbcHost{{"h2", 1436}}, "y"},
	}
	for _, c := range cases {
		parsed, ok := parseJDBCURL(c.raw)
		if !ok || parsed.kind != c.kind || !reflect.DeepEqual(parsed.hosts, c.hosts) || parsed.database != c.db {
			t.Errorf("parseJDBCURL(%q) = %+v, %v", c.raw, parsed, ok)
		}
	}
	for _, raw := range []string{
		"", " jdbc:mysql://h/x", "JDBC:MYSQL://h/x", "mysql://h/x", "jdbc:mysql:h/x", "jdbc:dm://h/x", "jdbc:oracle:thin:@127.0.0.1:1521:xe", `jdbc:sqlserver://h\sqlexpress;databaseName=x`, "jdbc:sqlserver://h:0;databaseName=x",
		"jdbc:sqlserver://h;instanceName=sqlexpress", `jdbc:sqlserver://;serverName=h\sqlexpress`, "jdbc:sqlserver://h;portNumber=abc",
		"jdbc:mysql://user:pw@h/x", "jdbc:mysql://address=(host=h)(port=3306)/x", "jdbc:mysql://h:0/x", "jdbc:mysql://h:70000/x",
		"jdbc:mysql://h:abc/x", "jdbc:mysql://[::1/x", "jdbc:mysql://h/x?a=%zz",
	} {
		if parsed, ok := parseJDBCURL(raw); ok {
			t.Errorf("parseJDBCURL(%q) = %+v，期望不支持", raw, parsed)
		}
	}
}

func TestMySQLTLS(t *testing.T) {
	cases := map[string]string{
		"": "preferred", "useSSL=false": "false", "useSSL=true": "skip-verify", "sslMode=DISABLED&useSSL=true": "false",
		"sslMode=required": "skip-verify", "sslMode=VERIFY_CA": "true", "sslMode=VERIFY_IDENTITY": "true",
		"sslMode=PREFERRED&useSSL=false": "preferred",
	}
	for query, want := range cases {
		params, _ := url.ParseQuery(query)
		if got := mysqlTLS(params); got != want {
			t.Errorf("mysqlTLS(%q) = %s，期望 %s", query, got, want)
		}
	}
}

func TestMasterConfig(t *testing.T) {
	config := masterConfig("mysql://ro%20ot:secret-pw@127.0.0.1:3306/yudao?charset=utf8mb4&tls=custom&password=leak&timezone=Asia%2FShanghai")
	if config == nil || config.ID != IDMaster || config.Name != "master" || config.Username != "ro ot" || config.Password != nil ||
		config.URL != "jdbc:mysql://127.0.0.1:3306/yudao?charset=utf8mb4&timezone=Asia%2FShanghai" {
		t.Fatalf("masterConfig = %+v", config)
	}
	config = masterConfig("postgresql://u:secret-pw@127.0.0.1:5432/yudao?sslmode=disable&password=leak")
	if config == nil || config.Username != "u" || config.URL != "jdbc:postgresql://127.0.0.1:5432/yudao?sslmode=disable" {
		t.Fatalf("masterConfig(postgresql) = %+v", config)
	}
	config = masterConfig("sqlserver://sa:secret-pw@127.0.0.1:1433/yudao?encrypt=disable&password=leak")
	if config == nil || config.Username != "sa" || config.URL != "jdbc:sqlserver://127.0.0.1:1433;databaseName=yudao;encrypt=disable" {
		t.Fatalf("masterConfig(sqlserver) = %+v", config)
	}
	for _, raw := range []string{"", "redis://u:p@h/0", "mysql:///db", "postgres:///db", "::"} {
		if config := masterConfig(raw); config != nil {
			t.Errorf("masterConfig(%q) = %+v，期望 nil", raw, config)
		}
	}
}

// TestUnsupportedAndUnreachable 不支持的地址直接失败；连不上的端口在超时之内失败。
func TestUnsupportedAndUnreachable(t *testing.T) {
	ctx := context.Background()
	if isConnectionOK(ctx, "jdbc:oracle:thin:@127.0.0.1:1521:xe", "u", "p") {
		t.Error("Oracle 地址不应连上")
	}
	start := time.Now()
	for _, raw := range []string{"jdbc:mysql://127.0.0.1:1/x", "jdbc:postgresql://127.0.0.1:1/x", "jdbc:sqlserver://127.0.0.1:1;databaseName=x"} {
		if isConnectionOK(ctx, raw, "u", "p") {
			t.Errorf("%s 不应连上", raw)
		}
	}
	if elapsed := time.Since(start); elapsed > 2*connectTimeout {
		t.Errorf("连不上的地址耗时 %s", elapsed)
	}
}

func TestPGQuote(t *testing.T) {
	if got := pgQuote(`a b'c\d`); got != `'a b\'c\\d'` {
		t.Errorf("pgQuote = %s", got)
	}
}
