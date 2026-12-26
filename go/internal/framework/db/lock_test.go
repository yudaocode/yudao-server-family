package db

import (
	"bytes"
	"context"
	"crypto/sha1"
	"database/sql"
	"database/sql/driver"
	"encoding/hex"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/url"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

func TestSequenceName(t *testing.T) {
	for table, want := range map[string]string{
		"system_oauth2_refresh_token": "system_oauth2_access_token_seq",
		"system_oauth2_access_token":  "system_oauth2_access_token_seq",
		"system_users":                "system_users_seq",
		"system_sms_code":             "system_sms_code_seq",
	} {
		if got := sequenceName(table); got != want {
			t.Errorf("sequenceName(%q) = %q，应为 %q", table, got, want)
		}
	}
}

// TestWithNamedLock 在真实库上核对命名锁：持锁期间同名再取报 ErrLockBusy、不同名照常，fn 返回（提交或回滚）后
// 锁已释放，单连接池时 fn 用 tx 查询不会等连接。只在设置 YUDAO_TEST_MYSQL_URL、YUDAO_TEST_POSTGRES_URL 或
// YUDAO_TEST_SQLSERVER_URL（指向专门为测试启动的库）时运行，不建表、不写数据。
func TestWithNamedLock(t *testing.T) {
	ran := false
	for _, env := range []string{"YUDAO_TEST_MYSQL_URL", "YUDAO_TEST_POSTGRES_URL", "YUDAO_TEST_SQLSERVER_URL"} {
		rawURL := os.Getenv(env)
		if rawURL == "" {
			continue
		}
		ran = true
		t.Run(env, func(t *testing.T) {
			ctx := context.Background()
			gdb := openLockTestDB(t, rawURL, 2)
			name := "lock_test:" + time.Now().Format("150405.000000000")
			other := func(lockName string) error {
				return WithNamedLock(ctx, gdb, lockName, func(tx *gorm.DB) error { return ping(tx) })
			}
			err := WithNamedLock(ctx, gdb, name, func(tx *gorm.DB) error {
				if err := ping(tx); err != nil {
					return err
				}
				if err := other(name); !errors.Is(err, ErrLockBusy) {
					t.Errorf("持锁期间同名再取应为 ErrLockBusy，实际 %v", err)
				}
				if err := other(name + ":other"); err != nil {
					t.Errorf("不同名的锁应照常取得：%v", err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := other(name); err != nil {
				t.Fatalf("提交后锁应已释放：%v", err)
			}
			failure := errors.New("synthetic")
			if err := WithNamedLock(ctx, gdb, name, func(*gorm.DB) error { return failure }); !errors.Is(err, failure) {
				t.Fatalf("fn 的错误应原样返回，实际 %v", err)
			}
			if err := other(name); err != nil {
				t.Fatalf("回滚后锁应已释放：%v", err)
			}

			single := openLockTestDB(t, rawURL, 1)
			done := make(chan error, 1)
			go func() {
				done <- WithNamedLock(ctx, single, name, func(tx *gorm.DB) error { return ping(tx) })
			}()
			select {
			case err := <-done:
				if err != nil {
					t.Fatal(err)
				}
			case <-time.After(10 * time.Second):
				t.Fatal("单连接池时 fn 用 tx 查询不应等待连接")
			}
		})
	}
	if !ran {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL、YUDAO_TEST_POSTGRES_URL 或 YUDAO_TEST_SQLSERVER_URL")
	}
}

func openLockTestDB(t *testing.T, rawURL string, maxOpen int) *gorm.DB {
	t.Helper()
	gdb, err := Open(rawURL, time.Local, maxOpen)
	if err != nil {
		t.Fatal(err)
	}
	sqlDB, err := gdb.DB()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = sqlDB.Close() })
	return gdb
}

func ping(tx *gorm.DB) error {
	var one int
	return tx.Raw("SELECT 1").Scan(&one).Error
}

// TestWithNamedLockMySQLOutcomes 用脚本化的驱动核对 MySQL 分支对 GET_LOCK、RELEASE_LOCK 各种结果的处置：只有 0 是
// ErrLockBusy 且连接放回池；NULL、其它值、查询出错按错误返回并丢弃连接；释放出错、返回值不是 1、一直不应答（超过
// namedLockReleaseTimeout）时返回值仍是事务的结果，记一条 WARN 并丢弃连接；调用方取消后照样发出释放。
func TestWithNamedLockMySQLOutcomes(t *testing.T) {
	setReleaseTimeout(t, 100*time.Millisecond)
	failure := errors.New("synthetic")
	cases := []struct {
		name       string
		getLock    any // int64、nil（NULL）或 error
		release    any // int64、nil（NULL）、error 或 hang
		fnErr      error
		cancelInFn bool
		wantErr    func(error) bool
		wantFn     bool
		wantClosed int
		wantWarn   bool
	}{
		{name: "被占用", getLock: int64(0), wantErr: isBusy},
		{name: "GET_LOCK 返回 NULL", getLock: nil, wantErr: isLockError, wantClosed: 1},
		{name: "GET_LOCK 返回其它值", getLock: int64(2), wantErr: isLockError, wantClosed: 1},
		{name: "GET_LOCK 查询出错", getLock: failure, wantErr: func(err error) bool { return isLockError(err) && errors.Is(err, failure) }, wantClosed: 1},
		{name: "正常释放", getLock: int64(1), release: int64(1), wantErr: isNil, wantFn: true},
		{name: "fn 出错照常释放", getLock: int64(1), release: int64(1), fnErr: failure, wantErr: isFailure(failure), wantFn: true},
		{name: "释放返回 0", getLock: int64(1), release: int64(0), wantErr: isNil, wantFn: true, wantClosed: 1, wantWarn: true},
		{name: "释放返回 NULL", getLock: int64(1), release: nil, wantErr: isNil, wantFn: true, wantClosed: 1, wantWarn: true},
		{name: "释放出错", getLock: int64(1), release: failure, wantErr: isNil, wantFn: true, wantClosed: 1, wantWarn: true},
		{name: "释放无应答", getLock: int64(1), release: hang, wantErr: isNil, wantFn: true, wantClosed: 1, wantWarn: true},
		{name: "释放无应答时 fn 的错误原样返回", getLock: int64(1), release: hang, fnErr: failure, wantErr: isFailure(failure), wantFn: true, wantClosed: 1, wantWarn: true},
		// 取消后 database/sql 在后台回滚，先于提交完成时提交返回 ErrTxDone，否则返回 Canceled，都没有提交
		{name: "调用方取消后仍释放", getLock: int64(1), release: int64(1), cancelInFn: true, wantErr: func(err error) bool {
			return errors.Is(err, context.Canceled) || errors.Is(err, sql.ErrTxDone)
		}, wantFn: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			connector := &fakeLockConnector{getLock: tc.getLock, release: tc.release}
			gdb := openFakeMySQL(t, connector)
			logs := captureWarn(t)
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			ranFn := false
			start := time.Now()
			err := WithNamedLock(ctx, gdb, "lock_test", func(tx *gorm.DB) error {
				ranFn = true
				if err := ping(tx); err != nil {
					return err
				}
				if tc.cancelInFn {
					cancel()
				}
				return tc.fnErr
			})
			if elapsed := time.Since(start); elapsed > 2*time.Second {
				t.Fatalf("应在释放超时后返回，实际用了 %v", elapsed)
			}
			if !tc.wantErr(err) {
				t.Fatalf("返回值不符：%v", err)
			}
			if ranFn != tc.wantFn {
				t.Fatalf("fn 是否执行：%v，应为 %v", ranFn, tc.wantFn)
			}
			if tc.wantFn && connector.releases.Load() != 1 {
				t.Fatalf("应发出一次 RELEASE_LOCK，实际 %d 次", connector.releases.Load())
			}
			if got := int(connector.closed.Load()); got != tc.wantClosed {
				t.Fatalf("丢弃的物理连接 %d 个，应为 %d", got, tc.wantClosed)
			}
			warned := strings.Contains(logs.String(), "释放命名锁失败")
			if warned != tc.wantWarn {
				t.Fatalf("WARN 是否出现：%v，应为 %v；日志：%s", warned, tc.wantWarn, logs.String())
			}
			if strings.Contains(logs.String(), "lock_test") {
				t.Fatalf("日志不应带锁名（短信的锁名含手机号）：%s", logs.String())
			}
		})
	}
}

// TestWithNamedLockMySQLUnanswered 在真实 MySQL 前放一个 TCP 代理，模拟服务端对释放、取锁一直不应答：吞掉客户端发出的
// RELEASE_LOCK 时，WithNamedLock 在 namedLockReleaseTimeout 后返回事务结果、丢弃连接，服务端随会话结束释放锁，单连接池
// 随后能重新建连；GET_LOCK 已送达而回包被丢弃（服务端已取得锁、客户端不知道）时按错误返回，同样丢弃连接、锁随之释放。
// 只在设置 YUDAO_TEST_MYSQL_URL 时运行，不建表、不写数据。
func TestWithNamedLockMySQLUnanswered(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_MYSQL_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL")
	}
	setReleaseTimeout(t, 500*time.Millisecond)
	parsed, err := url.Parse(rawURL)
	if err != nil {
		t.Fatal("YUDAO_TEST_MYSQL_URL 格式不对")
	}
	proxy := startLockProxy(t, parsed.Host)
	viaProxy := *parsed
	viaProxy.Host = proxy.addr()
	gdb := openLockTestDB(t, viaProxy.String(), 1)
	direct := openLockTestDB(t, rawURL, 2)
	ctx := context.Background()
	name := "lock_test:" + time.Now().Format("150405.000000000")

	proxy.set(true, false)
	logs := captureWarn(t)
	start := time.Now()
	done := make(chan error, 1)
	go func() {
		done <- WithNamedLock(ctx, gdb, name, func(tx *gorm.DB) error { return ping(tx) })
	}()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("释放无应答不应改变事务结果：%v", err)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("释放无应答时应在超时后返回")
	}
	elapsed := time.Since(start)
	if proxy.swallowed() != 1 || elapsed < 500*time.Millisecond {
		t.Fatalf("代理应吞掉一次 RELEASE_LOCK 并让调用方等到超时，实际吞掉 %d 次、用时 %v", proxy.swallowed(), elapsed)
	}
	if !strings.Contains(logs.String(), "释放命名锁失败") {
		t.Fatalf("应记 WARN：%s", logs.String())
	}
	t.Logf("释放无应答：%v 后返回，WARN=%q", elapsed.Round(time.Millisecond), strings.TrimSpace(logs.String()))
	waitLockFree(t, direct, name)
	proxy.set(false, false)
	if err := WithNamedLock(ctx, gdb, name+":after", func(tx *gorm.DB) error { return ping(tx) }); err != nil {
		t.Fatalf("丢弃后单连接池应能重新建连：%v", err)
	}

	// 直接核对服务端实际持锁者。MySQL 9.6 已移除 SHA1()，沿用旧锁名格式在客户端计算。
	var database string
	if err := direct.Raw("SELECT DATABASE()").Scan(&database).Error; err != nil {
		t.Fatal(err)
	}
	sum := sha1.Sum([]byte(database + ":" + name))
	key := hex.EncodeToString(sum[:])
	proxy.set(false, true)
	shortCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	go func() {
		done <- WithNamedLock(shortCtx, gdb, name, func(*gorm.DB) error {
			t.Error("取锁结果未知时不应执行 fn")
			return nil
		})
	}()
	heldByServer := false
	for !heldByServer && shortCtx.Err() == nil {
		var holder sql.NullInt64
		if err := direct.Raw("SELECT IS_USED_LOCK(?)", key).Scan(&holder).Error; err != nil {
			t.Fatal(err)
		}
		heldByServer = holder.Valid
		time.Sleep(20 * time.Millisecond)
	}
	if !heldByServer {
		t.Fatal("GET_LOCK 应已送达并由服务端取得锁")
	}
	err = <-done
	if err == nil || errors.Is(err, ErrLockBusy) {
		t.Fatalf("取锁无回包应按数据库错误返回，实际 %v", err)
	}
	t.Logf("取锁无回包：服务端已取得锁，调用方返回 %v", err)
	if proxy.swallowed() != 2 {
		t.Fatalf("代理应丢弃 GET_LOCK 的回包，实际计数 %d", proxy.swallowed())
	}
	waitLockFree(t, direct, name)
	proxy.set(false, false)
	if err := WithNamedLock(ctx, gdb, name, func(tx *gorm.DB) error { return ping(tx) }); err != nil {
		t.Fatalf("丢弃后单连接池应能重新建连：%v", err)
	}
}

// waitLockFree 等服务端结束被丢弃的会话、释放 name（最多 10 秒）。
func waitLockFree(t *testing.T, gdb *gorm.DB, name string) {
	t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for {
		err := WithNamedLock(context.Background(), gdb, name, func(tx *gorm.DB) error { return ping(tx) })
		if err == nil {
			return
		}
		if !errors.Is(err, ErrLockBusy) || time.Now().After(deadline) {
			t.Fatalf("被丢弃的会话持有的锁应随会话结束释放：%v", err)
		}
		time.Sleep(100 * time.Millisecond)
	}
}

func setReleaseTimeout(t *testing.T, d time.Duration) {
	old := namedLockReleaseTimeout
	namedLockReleaseTimeout = d
	t.Cleanup(func() { namedLockReleaseTimeout = old })
}

// captureWarn 把默认 slog 换成写入缓冲区的文本日志，测试结束后还原。
func captureWarn(t *testing.T) *lockedBuffer {
	buf := &lockedBuffer{}
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(buf, &slog.HandlerOptions{Level: slog.LevelWarn})))
	t.Cleanup(func() { slog.SetDefault(old) })
	return buf
}

type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

func isNil(err error) bool  { return err == nil }
func isBusy(err error) bool { return errors.Is(err, ErrLockBusy) }
func isLockError(err error) bool {
	return err != nil && !errors.Is(err, ErrLockBusy) && strings.HasPrefix(err.Error(), "取命名锁失败")
}
func isFailure(want error) func(error) bool {
	return func(err error) bool { return errors.Is(err, want) }
}

// hang 让脚本化驱动的 RELEASE_LOCK 一直等到 context 结束。
var hang = struct{ hang bool }{true}

func openFakeMySQL(t *testing.T, connector *fakeLockConnector) *gorm.DB {
	t.Helper()
	sqlDB := sql.OpenDB(connector)
	sqlDB.SetMaxOpenConns(1)
	t.Cleanup(func() { _ = sqlDB.Close() })
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{Conn: sqlDB, SkipInitializeWithVersion: true}), &gorm.Config{
		Logger:                 logger.Discard,
		SkipDefaultTransaction: true,
		DisableAutomaticPing:   true,
	})
	if err != nil {
		t.Fatal(err)
	}
	return gdb
}

// fakeLockConnector 按脚本回答 GET_LOCK、RELEASE_LOCK，其它查询返回 1；closed 记被关闭（丢弃）的物理连接数。
type fakeLockConnector struct {
	getLock, release any
	releases, closed atomic.Int32
}

func (c *fakeLockConnector) Connect(context.Context) (driver.Conn, error) {
	return &fakeLockConn{c}, nil
}
func (c *fakeLockConnector) Driver() driver.Driver { return fakeLockDriver{} }

type fakeLockDriver struct{}

func (fakeLockDriver) Open(string) (driver.Conn, error) {
	return nil, errors.New("只经 Connector 打开")
}

type fakeLockConn struct{ c *fakeLockConnector }

func (fc *fakeLockConn) Prepare(string) (driver.Stmt, error) {
	return nil, errors.New("不支持预处理")
}
func (fc *fakeLockConn) Close() error              { fc.c.closed.Add(1); return nil }
func (fc *fakeLockConn) Begin() (driver.Tx, error) { return fakeLockTx{}, nil }
func (fc *fakeLockConn) BeginTx(context.Context, driver.TxOptions) (driver.Tx, error) {
	return fakeLockTx{}, nil
}

func (fc *fakeLockConn) QueryContext(ctx context.Context, query string, _ []driver.NamedValue) (driver.Rows, error) {
	result := any(int64(1))
	switch {
	case strings.Contains(query, "RELEASE_LOCK"):
		fc.c.releases.Add(1)
		result = fc.c.release
	case strings.Contains(query, "GET_LOCK"):
		result = fc.c.getLock
	}
	switch v := result.(type) {
	case error:
		return nil, v
	case struct{ hang bool }:
		<-ctx.Done()
		return nil, ctx.Err()
	}
	return &fakeLockRows{value: result}, nil
}

type fakeLockTx struct{}

func (fakeLockTx) Commit() error   { return nil }
func (fakeLockTx) Rollback() error { return nil }

type fakeLockRows struct {
	value any
	done  bool
}

func (r *fakeLockRows) Columns() []string { return []string{"v"} }
func (r *fakeLockRows) Close() error      { return nil }
func (r *fakeLockRows) Next(dest []driver.Value) error {
	if r.done {
		return io.EOF
	}
	r.done = true
	dest[0] = r.value
	return nil
}

// lockProxy 转发到 MySQL 的 TCP 代理：holdRelease 时吞掉含 RELEASE_LOCK 的客户端报文（服务端收不到，客户端等不到回包）；
// muteGetLock 时照常转发，但在含 GET_LOCK 的预处理之后、客户端发出执行（COM_STMT_EXECUTE）起丢弃该连接的全部服务端
// 回包：语句已送达执行，客户端收不到结果。
type lockProxy struct {
	ln          net.Listener
	target      string
	mu          sync.Mutex
	holdRelease bool
	muteGetLock bool
	count       int
}

func startLockProxy(t *testing.T, target string) *lockProxy {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	p := &lockProxy{ln: ln, target: target}
	t.Cleanup(func() { _ = ln.Close() })
	go func() {
		for {
			client, err := ln.Accept()
			if err != nil {
				return
			}
			go p.pipe(client)
		}
	}()
	return p
}

func (p *lockProxy) addr() string { return p.ln.Addr().String() }

func (p *lockProxy) set(holdRelease, muteGetLock bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.holdRelease, p.muteGetLock = holdRelease, muteGetLock
}

func (p *lockProxy) swallowed() int {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.count
}

// comStmtExecute MySQL 协议的 COM_STMT_EXECUTE 命令字节（报文头 3 字节长度、1 字节序号之后）。
const comStmtExecute = 0x17

func (p *lockProxy) pipe(client net.Conn) {
	server, err := net.Dial("tcp", p.target)
	if err != nil {
		_ = client.Close()
		return
	}
	closeBoth := func() { _ = client.Close(); _ = server.Close() }
	var muted atomic.Bool
	preparedGetLock := false
	go func() {
		defer closeBoth()
		buf := make([]byte, 64<<10)
		for {
			n, err := server.Read(buf)
			if n > 0 && !muted.Load() {
				if _, err := client.Write(buf[:n]); err != nil {
					return
				}
			}
			if err != nil {
				return
			}
		}
	}()
	defer closeBoth()
	buf := make([]byte, 64<<10)
	for {
		n, err := client.Read(buf)
		if n > 0 {
			chunk := buf[:n]
			p.mu.Lock()
			swallow := p.holdRelease && bytes.Contains(chunk, []byte("RELEASE_LOCK"))
			if p.muteGetLock && bytes.Contains(chunk, []byte("GET_LOCK")) {
				preparedGetLock = true
			}
			mute := preparedGetLock && !muted.Load() && len(chunk) > 4 && chunk[4] == comStmtExecute
			if swallow || mute {
				p.count++
			}
			p.mu.Unlock()
			if mute {
				muted.Store(true)
			}
			if !swallow {
				if _, err := server.Write(chunk); err != nil {
					return
				}
			}
		}
		if err != nil {
			return
		}
	}
}
