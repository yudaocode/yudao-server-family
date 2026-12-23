package datasource

import (
	"cmp"
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
	mssql "github.com/microsoft/go-mssqldb"

	fwdb "yudao-server-family/go/internal/framework/db"
)

// connectTimeout 连接校验的超时（Java 走 JDBC 驱动的默认值：Connector/J 不限时，pgjdbc 10 秒）。
const connectTimeout = 5 * time.Second

// jdbcHost JDBC 地址里的一个主机。
type jdbcHost struct {
	host string
	port int
}

// jdbcURL 解析后的 JDBC 地址：支持 `jdbc:mysql://`、`jdbc:postgresql://`，以及同样走 PostgreSQL 协议的
// `jdbc:opengauss://`、`jdbc:kingbase8://`（Java 自带这两种驱动）和 `jdbc:sqlserver://`。
type jdbcURL struct {
	kind     string // 使用的驱动：mysql、postgresql、sqlserver
	hosts    []jdbcHost
	database string
	params   url.Values // SQL Server 的属性名不分大小写，这里一律小写
}

// parseJDBCURL 按 Connector/J 与 pgjdbc 的常见写法解析：`jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]`。
// 主机为空时是 localhost，端口默认 3306、5432（金仓 54321）；IPv6 主机写在方括号里。前缀区分大小写、不去空白
// （DriverManager 找不到接受该地址的驱动时同样失败）。其它写法（Connector/J 的 `address=(…)`、带 `用户@` 的主机）
// 不支持，按无法连接处理。
func parseJDBCURL(raw string) (*jdbcURL, bool) {
	address, ok := strings.CutPrefix(raw, "jdbc:")
	if !ok {
		return nil, false
	}
	subprotocol, rest, ok := strings.Cut(address, "://")
	if !ok {
		return nil, false
	}
	parsed := jdbcURL{kind: "postgresql"}
	defaultPort := 5432
	switch subprotocol {
	case "mysql":
		parsed.kind, defaultPort = "mysql", 3306
	case "postgresql", "opengauss":
	case "kingbase8":
		defaultPort = 54321
	case "sqlserver":
		return parseSQLServerURL(rest)
	default:
		return nil, false
	}
	rest, query, _ := strings.Cut(rest, "?")
	params, err := url.ParseQuery(query)
	if err != nil {
		return nil, false
	}
	parsed.params = params
	authority, database, _ := strings.Cut(rest, "/")
	if parsed.database, err = url.PathUnescape(database); err != nil {
		return nil, false
	}
	if strings.ContainsAny(authority, "@()") {
		return nil, false
	}
	for _, item := range strings.Split(authority, ",") {
		host, port, ok := splitHostPort(item, defaultPort)
		if !ok {
			return nil, false
		}
		parsed.hosts = append(parsed.hosts, jdbcHost{host: host, port: port})
	}
	return &parsed, true
}

// sqlServerSynonyms mssql-jdbc 的属性别名（SQLServerDriver.driverPropertiesSynonyms），与原名是同一个属性。
var sqlServerSynonyms = map[string]string{"server": "servername", "port": "portnumber", "database": "databasename"}

// parseSQLServerURL mssql-jdbc 的 `主机[:端口][;属性=值]…`，端口默认 1433。属性 serverName、portNumber 覆盖前面的
// 主机与端口，同名属性以最后一个为准。实例名（`主机\实例`、instanceName）不支持。
func parseSQLServerURL(rest string) (*jdbcURL, bool) {
	authority, properties, _ := strings.Cut(rest, ";")
	host, port, ok := splitHostPort(authority, 1433)
	if !ok || strings.ContainsAny(authority, `\/?@,`) {
		return nil, false
	}
	params := url.Values{}
	for _, property := range strings.Split(properties, ";") {
		key, value, _ := strings.Cut(property, "=")
		key = strings.ToLower(strings.TrimSpace(key))
		params.Set(cmp.Or(sqlServerSynonyms[key], key), strings.TrimSpace(value))
	}
	if params.Get("instancename") != "" || strings.Contains(params.Get("servername"), `\`) {
		return nil, false
	}
	if text := params.Get("portnumber"); text != "" {
		if _, port, ok = splitHostPort(":"+text, 1433); !ok {
			return nil, false
		}
	}
	return &jdbcURL{
		kind: "sqlserver", hosts: []jdbcHost{{host: cmp.Or(params.Get("servername"), host), port: port}}, params: params,
		database: params.Get("databasename"),
	}, true
}

func splitHostPort(item string, defaultPort int) (string, int, bool) {
	host, portText := item, ""
	if strings.HasPrefix(item, "[") {
		end := strings.Index(item, "]")
		if end < 0 {
			return "", 0, false
		}
		host, portText = item[1:end], item[end+1:]
		if portText != "" {
			if !strings.HasPrefix(portText, ":") {
				return "", 0, false
			}
			portText = portText[1:]
		}
	} else if i := strings.LastIndex(item, ":"); i >= 0 {
		host, portText = item[:i], item[i+1:]
	}
	if host == "" {
		host = "localhost"
	}
	port := defaultPort
	if portText != "" {
		value, err := strconv.Atoi(portText)
		if err != nil || value <= 0 || value > 65535 {
			return "", 0, false
		}
		port = value
	}
	return host, port, true
}

// isConnectionOK JdbcUtils#isConnectionOK：能建立连接即为成功，任何错误都按失败。多个主机依次尝试。
func isConnectionOK(ctx context.Context, rawURL, username, password string) bool {
	parsed, ok := parseJDBCURL(rawURL)
	if !ok {
		return false
	}
	ctx, cancel := context.WithTimeout(ctx, connectTimeout)
	defer cancel()
	for _, host := range parsed.hosts {
		var err error
		switch parsed.kind {
		case "mysql":
			err = pingMySQL(ctx, parsed, host, username, password)
		case "sqlserver":
			err = pingSQLServer(ctx, parsed, host, username, password)
		default:
			err = pingPostgreSQL(ctx, parsed, host, username, password)
		}
		if err == nil {
			return true
		}
	}
	return false
}

// mysqlTLS Connector/J 的 sslMode（默认 PREFERRED；旧参数 useSSL=false 即 DISABLED、useSSL=true 即 REQUIRED）
// 换成 go-sql-driver 的 tls：PREFERRED→preferred，REQUIRED→skip-verify，VERIFY_CA 与 VERIFY_IDENTITY→true
// （Go 的 true 同时校验证书链与主机名，比 VERIFY_CA 严格）。
func mysqlTLS(params url.Values) string {
	mode := strings.ToUpper(params.Get("sslMode"))
	if mode == "" {
		switch strings.ToLower(params.Get("useSSL")) {
		case "false":
			mode = "DISABLED"
		case "true":
			mode = "REQUIRED"
		default:
			mode = "PREFERRED"
		}
	}
	switch mode {
	case "DISABLED":
		return "false"
	case "REQUIRED":
		return "skip-verify"
	case "VERIFY_CA", "VERIFY_IDENTITY":
		return "true"
	default:
		return "preferred"
	}
}

// pingMySQL 其余 Connector/J 参数（serverTimezone、allowPublicKeyRetrieval 等）不影响能否连上，不转换。
// go-sql-driver 在明文连接上会自动向服务端取 RSA 公钥完成 caching_sha2_password 认证。
func pingMySQL(ctx context.Context, parsed *jdbcURL, host jdbcHost, username, password string) error {
	conn, err := openMySQL(parsed, host, username, password)
	if err != nil {
		return err
	}
	defer conn.Close()
	return conn.PingContext(ctx)
}

func openMySQL(parsed *jdbcURL, host jdbcHost, username, password string) (*sql.DB, error) {
	config := mysql.NewConfig()
	config.User, config.Passwd, config.DBName = username, password, parsed.database
	config.Net, config.Addr = "tcp", net.JoinHostPort(host.host, strconv.Itoa(host.port))
	config.Timeout, config.ReadTimeout, config.WriteTimeout = connectTimeout, connectTimeout, connectTimeout
	config.TLSConfig = mysqlTLS(parsed.params)
	connector, err := mysql.NewConnector(config)
	if err != nil {
		return nil, err
	}
	return sql.OpenDB(connector), nil
}

func pingSQLServer(ctx context.Context, parsed *jdbcURL, host jdbcHost, username, password string) error {
	conn, err := openSQLServer(parsed, host, username, password)
	if err != nil {
		return err
	}
	defer conn.Close()
	return conn.PingContext(ctx)
}

// openSQLServer mssql-jdbc 的 encrypt（默认 true，校验服务器证书）与 trustServerCertificate 交给 go-mssqldb，其余属性不转换。
func openSQLServer(parsed *jdbcURL, host jdbcHost, username, password string) (*sql.DB, error) {
	query := url.Values{
		"encrypt":                {strings.ToLower(cmp.Or(parsed.params.Get("encrypt"), "true"))},
		"trustservercertificate": {strings.ToLower(cmp.Or(parsed.params.Get("trustservercertificate"), "false"))},
		"dial timeout":           {strconv.Itoa(int(connectTimeout / time.Second))},
	}
	if parsed.database != "" {
		query.Set("database", parsed.database)
	}
	connector, err := mssql.NewConnector((&url.URL{
		Scheme: "sqlserver", User: url.UserPassword(username, password),
		Host: net.JoinHostPort(host.host, strconv.Itoa(host.port)), RawQuery: query.Encode(),
	}).String())
	if err != nil {
		return nil, err
	}
	return sql.OpenDB(connector), nil
}

// dbType 地址对应的数据库类型。
func (u jdbcURL) dbType() fwdb.DbType {
	switch u.kind {
	case "mysql":
		return fwdb.DbTypeMySQL
	case "sqlserver":
		return fwdb.DbTypeSQLServer
	default:
		return fwdb.DbTypePostgreSQL
	}
}

// OpenJDBC 按 JDBC 地址打开一个外部数据源的连接（代码生成读取表结构用，每次请求新建、用完即关）。多个主机依次尝试，
// 第一个能连上的为准；地址不支持或都连不上时返回错误（Java 由 MyBatis Plus Generator 建连失败，按系统异常处理）。
func OpenJDBC(ctx context.Context, rawURL, username, password string) (*sql.DB, fwdb.DbType, error) {
	parsed, ok := parseJDBCURL(rawURL)
	if !ok {
		return nil, "", errors.New("不支持的 JDBC 地址（只支持 jdbc:mysql://、jdbc:postgresql://、jdbc:opengauss://、jdbc:kingbase8://、jdbc:sqlserver://）")
	}
	pingCtx, cancel := context.WithTimeout(ctx, connectTimeout)
	defer cancel()
	var lastErr error
	for _, host := range parsed.hosts {
		var conn *sql.DB
		var err error
		switch parsed.kind {
		case "mysql":
			conn, err = openMySQL(parsed, host, username, password)
		case "sqlserver":
			conn, err = openSQLServer(parsed, host, username, password)
		default:
			var config *pgx.ConnConfig
			if config, err = postgreSQLConfig(parsed, host, username, password); err == nil {
				conn = stdlib.OpenDB(*config)
			}
		}
		if err == nil {
			if err = conn.PingContext(pingCtx); err == nil {
				conn.SetMaxOpenConns(1)
				return conn, parsed.dbType(), nil
			}
			_ = conn.Close()
		}
		lastErr = err
	}
	return nil, "", fmt.Errorf("连接数据源失败: %w", lastErr)
}

// pingPostgreSQL pgjdbc 的 sslmode（默认 prefer；只写 ssl=true 时为 verify-full）原样交给 pgx；currentSchema 作为
// search_path、ApplicationName 作为 application_name 随启动参数发送，其余参数不转换。库名为空时与 pgjdbc 一样用用户名。
func pingPostgreSQL(ctx context.Context, parsed *jdbcURL, host jdbcHost, username, password string) error {
	config, err := postgreSQLConfig(parsed, host, username, password)
	if err != nil {
		return err
	}
	conn, err := pgx.ConnectConfig(ctx, config)
	if err != nil {
		return err
	}
	defer conn.Close(context.Background())
	return conn.Ping(ctx)
}

func postgreSQLConfig(parsed *jdbcURL, host jdbcHost, username, password string) (*pgx.ConnConfig, error) {
	sslmode := parsed.params.Get("sslmode")
	if sslmode == "" {
		sslmode = "prefer"
		if strings.EqualFold(parsed.params.Get("ssl"), "true") {
			sslmode = "verify-full"
		}
	}
	settings := []string{
		"host=" + pgQuote(host.host), "port=" + strconv.Itoa(host.port), "user=" + pgQuote(username),
		"password=" + pgQuote(password), "sslmode=" + pgQuote(sslmode),
		"connect_timeout=" + strconv.Itoa(int(connectTimeout/time.Second)),
	}
	if parsed.database != "" {
		settings = append(settings, "dbname="+pgQuote(parsed.database))
	}
	config, err := pgx.ParseConfig(strings.Join(settings, " "))
	if err != nil {
		return nil, err
	}
	if schema := parsed.params.Get("currentSchema"); schema != "" {
		config.RuntimeParams["search_path"] = schema
	}
	if name := parsed.params.Get("ApplicationName"); name != "" {
		config.RuntimeParams["application_name"] = name
	}
	return config, nil
}

// pgQuote libpq 关键字/值连接串的单引号转义。
func pgQuote(value string) string {
	return "'" + strings.NewReplacer(`\`, `\\`, `'`, `\'`).Replace(value) + "'"
}
