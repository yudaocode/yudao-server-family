package file

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/json"
	"errors"
	"io"
	"net"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"

	"yudao-server-family/go/internal/infra/enums"
)

func TestRemotePath(t *testing.T) {
	cases := []struct {
		basePath, path, filePath, dir, name string
	}{
		{"/data", "20261206/a.png", "/data/20261206/a.png", "/data/20261206/", "a.png"},
		{"base", "d/20261206/中文 a.png", "base/d/20261206/中文 a.png", "base/d/20261206/", "中文 a.png"},
		{"/", "a.png", "//a.png", "//", "a.png"},
	}
	for _, c := range cases {
		filePath, dir, name := remotePath(c.basePath, c.path)
		if filePath != c.filePath || dir != c.dir || name != c.name {
			t.Errorf("remotePath(%q, %q) = %q, %q, %q", c.basePath, c.path, filePath, dir, name)
		}
	}
}

func TestSplitDirs(t *testing.T) {
	cases := map[string][]string{
		"/data/20261206/": {"", "data", "20261206"},
		"base/d/":         {"base", "d"},
		"  /a//b\\c/ ":    {"", "a", "b", "c"},
		"/":               {},
		"":                {""},
		// hutool StrUtil.trim：U+FEFF、U+3164 去掉；U+0085 不是 hutool 空白，留在第一段（strings.TrimSpace 会去掉）
		"\ufeff/a/b\u3164": {"", "a", "b"},
		"\u0085/a":         {"\u0085", "a"},
	}
	for in, want := range cases {
		got := splitDirs(in)
		if len(got) == 0 && len(want) == 0 {
			continue
		}
		if !reflect.DeepEqual(got, want) {
			t.Errorf("splitDirs(%q) = %q，期望 %q", in, got, want)
		}
	}
}

func TestFTPMode(t *testing.T) {
	build := func(mode any) (fileClient, error) {
		config, err := parseClientConfig(enums.FileStorageFTP, map[string]any{
			"basePath": "/data", "domain": "http://127.0.0.1", "host": "127.0.0.1", "port": json.Number("21"),
			"username": "u", "password": "p", "mode": mode,
		})
		if err != nil {
			t.Fatal(err)
		}
		return newFileClient(nil, 1, config)
	}
	if client, err := build("Passive"); err != nil || client == nil {
		t.Errorf("Passive：%v", err)
	}
	if _, err := build("Active"); err != errFTPActiveMode {
		t.Errorf("Active 应返回 errFTPActiveMode，实际 %v", err)
	}
	// hutool FtpMode.valueOf 区分大小写
	for _, mode := range []string{"passive", "PASSIVE", "Other"} {
		if _, err := build(mode); err == nil {
			t.Errorf("mode %q 应报错", mode)
		}
	}
}

// sftpTestServer 进程内的 SFTP 服务器：密码认证，文件操作限定在 root 目录。返回主机与端口。
func sftpTestServer(t *testing.T, user, password, root string) (string, int) {
	t.Helper()
	return sftpGatedServer(t, user, password, root, nil)
}

// sftpGate 让进程内的 SFTP 服务器暂停应答（子系统请求的答复与 SFTP 响应都停住，模拟服务器不再响应），并记录服务器一侧
// 读到连接关闭的时刻。用于一条连接的用例。
type sftpGate struct {
	mu        sync.Mutex
	paused    chan struct{}
	closed    chan struct{}
	closeOnce sync.Once
}

func newSFTPGate(t *testing.T) *sftpGate {
	gate := &sftpGate{closed: make(chan struct{})}
	// 用例结束时放行，让停住的服务器协程退出
	t.Cleanup(gate.resume)
	return gate
}

func (g *sftpGate) pause() {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.paused == nil {
		g.paused = make(chan struct{})
	}
}

func (g *sftpGate) resume() {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.paused != nil {
		close(g.paused)
		g.paused = nil
	}
}

func (g *sftpGate) wait() {
	if g == nil {
		return
	}
	g.mu.Lock()
	paused := g.paused
	g.mu.Unlock()
	if paused != nil {
		<-paused
	}
}

// waitClosed 等服务器一侧读到 TCP 关闭，超过 limit 时失败。
func (g *sftpGate) waitClosed(t *testing.T, limit time.Duration) {
	t.Helper()
	select {
	case <-g.closed:
	case <-time.After(limit):
		t.Fatalf("%s 内服务器没有读到连接关闭", limit)
	}
}

// gatedChannel 服务器写出前先过闸。
type gatedChannel struct {
	ssh.Channel
	gate *sftpGate
}

func (c gatedChannel) Write(p []byte) (int, error) {
	c.gate.wait()
	return c.Channel.Write(p)
}

// watchedConn 服务器一侧的 TCP：读出错（客户端关闭）时通知闸门。
type watchedConn struct {
	net.Conn
	gate *sftpGate
}

func (c watchedConn) Read(p []byte) (int, error) {
	n, err := c.Conn.Read(p)
	if err != nil {
		c.gate.closeOnce.Do(func() { close(c.gate.closed) })
	}
	return n, err
}

// sftpGatedServer 同 sftpTestServer，gate 非 nil 时服务器的答复经过闸门。
func sftpGatedServer(t *testing.T, user, password, root string, gate *sftpGate) (string, int) {
	t.Helper()
	_, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	signer, err := ssh.NewSignerFromKey(key)
	if err != nil {
		t.Fatal(err)
	}
	config := &ssh.ServerConfig{PasswordCallback: func(meta ssh.ConnMetadata, pw []byte) (*ssh.Permissions, error) {
		if meta.User() == user && string(pw) == password {
			return nil, nil
		}
		return nil, io.ErrUnexpectedEOF
	}}
	config.AddHostKey(signer)
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = listener.Close() })
	go func() {
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			if gate != nil {
				conn = watchedConn{Conn: conn, gate: gate}
			}
			go serveSFTPConn(conn, config, root, gate)
		}
	}()
	addr := listener.Addr().(*net.TCPAddr)
	return addr.IP.String(), addr.Port
}

func serveSFTPConn(conn net.Conn, config *ssh.ServerConfig, root string, gate *sftpGate) {
	defer conn.Close()
	serverConn, channels, requests, err := ssh.NewServerConn(conn, config)
	if err != nil {
		return
	}
	defer serverConn.Close()
	go ssh.DiscardRequests(requests)
	for newChannel := range channels {
		if newChannel.ChannelType() != "session" {
			_ = newChannel.Reject(ssh.UnknownChannelType, "unsupported")
			continue
		}
		channel, requests, err := newChannel.Accept()
		if err != nil {
			return
		}
		go func() {
			for request := range requests {
				ok := request.Type == "subsystem" && len(request.Payload) >= 8 && string(request.Payload[4:]) == "sftp"
				gate.wait()
				_ = request.Reply(ok, nil)
				if ok {
					var served io.ReadWriteCloser = channel
					if gate != nil {
						served = gatedChannel{Channel: channel, gate: gate}
					}
					server, err := sftp.NewServer(served, sftp.WithServerWorkingDirectory(root))
					if err == nil {
						_ = server.Serve()
					}
					_ = channel.Close()
					return
				}
			}
		}()
	}
}

func TestSFTPClientRoundTrip(t *testing.T) {
	root := t.TempDir()
	host, port := sftpTestServer(t, "tester", "secret", root)
	config, err := parseClientConfig(enums.FileStorageSFTP, map[string]any{
		"basePath": filepath.Join(root, "base"), "domain": "http://files.example.com", "host": host, "port": json.Number(strconv.Itoa(port)),
		"username": "tester", "password": "secret",
	})
	if err != nil {
		t.Fatal(err)
	}
	client, err := newFileClient(nil, 9, config)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	content := bytes.Repeat([]byte("sftp-内容-"), 100000) // 约 1 MB，跨多次写入

	got, err := client.upload(ctx, bytes.NewReader(content), "d/20261206/中文 a.png", "image/png", nil)
	if err != nil {
		t.Fatalf("上传: %v", err)
	}
	if want := "http://files.example.com/admin-api/infra/file/9/get/d/20261206/%E4%B8%AD%E6%96%87%20a.png"; got != want {
		t.Errorf("URL = %q，期望 %q", got, want)
	}
	onDisk, err := os.ReadFile(filepath.Join(root, "base", "d", "20261206", "中文 a.png"))
	if err != nil || !bytes.Equal(onDisk, content) {
		t.Fatalf("磁盘内容与上传不一致：%v", err)
	}
	// 同名覆盖：新内容更短时旧内容不残留
	if _, err := client.upload(ctx, bytes.NewReader([]byte("short")), "d/20261206/中文 a.png", "image/png", nil); err != nil {
		t.Fatalf("覆盖上传: %v", err)
	}
	stream, err := client.open(ctx, "d/20261206/中文 a.png")
	if err != nil || stream == nil {
		t.Fatalf("打开: %v", err)
	}
	read, err := io.ReadAll(stream)
	_ = stream.Close()
	if err != nil || string(read) != "short" {
		t.Fatalf("读取 = %q, %v", read, err)
	}

	// Java 的 JSch get、rm 对不存在的文件抛异常，不返回 null、不当作成功
	if stream, err := client.open(ctx, "d/20261206/none.png"); err == nil {
		_ = stream.Close()
		t.Error("不存在的文件 open 应返回错误")
	}
	if err := client.delete(ctx, "d/20261206/none.png"); err == nil {
		t.Error("删除不存在的文件应返回错误")
	}
	if err := client.delete(ctx, "d/20261206/中文 a.png"); err != nil {
		t.Fatalf("删除: %v", err)
	}
	if _, err := os.Stat(filepath.Join(root, "base", "d", "20261206", "中文 a.png")); !os.IsNotExist(err) {
		t.Errorf("删除后文件仍在：%v", err)
	}
	if err := client.delete(ctx, "d/20261206"); err == nil {
		t.Error("删除目录应返回错误")
	}
}

func TestSFTPClientWrongPassword(t *testing.T) {
	root := t.TempDir()
	host, port := sftpTestServer(t, "tester", "secret", root)
	config, err := parseClientConfig(enums.FileStorageSFTP, map[string]any{
		"basePath": root, "domain": "http://files.example.com", "host": host, "port": json.Number(strconv.Itoa(port)),
		"username": "tester", "password": "wrong-password",
	})
	if err != nil {
		t.Fatal(err)
	}
	client, err := newFileClient(nil, 9, config)
	if err != nil {
		t.Fatal(err)
	}
	_, err = client.upload(context.Background(), bytes.NewReader([]byte("x")), "a.txt", "text/plain", nil)
	if err == nil {
		t.Fatal("密码错误应报错")
	}
	if bytes.Contains([]byte(err.Error()), []byte("wrong-password")) {
		t.Errorf("错误信息不应带密码：%v", err)
	}
}

// gatedSFTPClient 连到带闸门的进程内服务器，basePath 为服务器的根目录。
func gatedSFTPClient(t *testing.T, gate *sftpGate, ioTimeout, closeTimeout time.Duration) (sftpClient, string) {
	t.Helper()
	root := t.TempDir()
	host, port := sftpGatedServer(t, "tester", "secret", root, gate)
	client := newSFTPClient(9, ClientConfig{class: classOfStorage(enums.FileStorageSFTP), values: map[string]any{
		"basePath": root, "domain": "http://files.example.com", "host": host, "port": int32(port),
		"username": "tester", "password": "secret",
	}}).(sftpClient)
	client.ioTimeout, client.closeTimeout = ioTimeout, closeTimeout
	return client, root
}

// finishWithin 在 limit 内等 fn 返回，超时即失败。
func finishWithin[T any](t *testing.T, limit time.Duration, fn func() T) T {
	t.Helper()
	done := make(chan T, 1)
	go func() { done <- fn() }()
	select {
	case v := <-done:
		return v
	case <-time.After(limit):
		t.Fatalf("%s 内没有返回", limit)
		var zero T
		return zero
	}
}

// openPaused 打开 a.txt、正常读一段后让服务器停止应答，返回下载流。
func openPaused(t *testing.T, ctx context.Context, client sftpClient, root string, gate *sftpGate) io.ReadCloser {
	t.Helper()
	if err := os.WriteFile(filepath.Join(root, "a.txt"), bytes.Repeat([]byte("x"), 1<<20), 0o600); err != nil {
		t.Fatal(err)
	}
	stream, err := client.open(ctx, "a.txt")
	if err != nil {
		t.Fatalf("打开: %v", err)
	}
	if _, err := stream.Read(make([]byte, 1024)); err != nil {
		t.Fatalf("第一次读取: %v", err)
	}
	gate.pause()
	return stream
}

func readUntilError(stream io.Reader) error {
	buffer := make([]byte, 1024)
	for {
		if _, err := stream.Read(buffer); err != nil {
			return err
		}
	}
}

// 服务器停止应答时取消请求：读取立即以取消结束、TCP 随即关闭，Close 不再等服务器（读写与收尾的时限都设得很长）。
func TestSFTPCancelDuringRead(t *testing.T) {
	gate := newSFTPGate(t)
	client, root := gatedSFTPClient(t, gate, time.Minute, time.Minute)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	stream := openPaused(t, ctx, client, root, gate)
	time.AfterFunc(100*time.Millisecond, cancel)
	err := finishWithin(t, 5*time.Second, func() error { return readUntilError(stream) })
	if !errors.Is(err, context.Canceled) {
		t.Errorf("读取应以取消结束，实际 %v", err)
	}
	gate.waitClosed(t, 5*time.Second)
	finishWithin(t, 5*time.Second, stream.Close)
}

// 服务器停止应答超过读写时限：读取以超时结束、TCP 随即关闭，Close 不再等服务器。
func TestSFTPReadTimeout(t *testing.T) {
	gate := newSFTPGate(t)
	client, root := gatedSFTPClient(t, gate, 300*time.Millisecond, time.Minute)
	stream := openPaused(t, context.Background(), client, root, gate)
	start := time.Now()
	err := finishWithin(t, 5*time.Second, func() error { return readUntilError(stream) })
	if err == nil || !strings.Contains(err.Error(), "SFTP 读取超时") {
		t.Errorf("读取应以超时结束，实际 %v", err)
	}
	if elapsed := time.Since(start); elapsed < 300*time.Millisecond {
		t.Errorf("不到读写时限就结束：%s", elapsed)
	}
	gate.waitClosed(t, 5*time.Second)
	finishWithin(t, 5*time.Second, stream.Close)
}

// 读完后服务器停止应答：Close 在收尾时限内返回并关闭 TCP，不随 pkg/sftp 一直等服务器关通道。
func TestSFTPCloseIsBoundedWhenServerStops(t *testing.T) {
	gate := newSFTPGate(t)
	client, root := gatedSFTPClient(t, gate, time.Minute, 300*time.Millisecond)
	if err := os.WriteFile(filepath.Join(root, "a.txt"), []byte("content"), 0o600); err != nil {
		t.Fatal(err)
	}
	stream, err := client.open(context.Background(), "a.txt")
	if err != nil {
		t.Fatalf("打开: %v", err)
	}
	if read, err := io.ReadAll(stream); err != nil || string(read) != "content" {
		t.Fatalf("读取 = %q, %v", read, err)
	}
	gate.pause()
	start := time.Now()
	finishWithin(t, 5*time.Second, stream.Close)
	if elapsed := time.Since(start); elapsed < 300*time.Millisecond {
		t.Errorf("服务器不应答时 Close 应等到收尾时限：%s", elapsed)
	}
	gate.waitClosed(t, 5*time.Second)
	// 重复关闭不再等待
	finishWithin(t, time.Second, stream.Close)
}

// 初始化 SFTP 子系统时取消：connect 以取消结束并释放连接（取消回调与初始化并发，-race 下核对所有权）。
func TestSFTPCancelDuringConnect(t *testing.T) {
	gate := newSFTPGate(t)
	client, _ := gatedSFTPClient(t, gate, time.Minute, time.Minute)
	gate.pause()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	time.AfterFunc(100*time.Millisecond, cancel)
	err := finishWithin(t, 5*time.Second, func() error {
		stream, err := client.open(ctx, "a.txt")
		if err == nil {
			_ = stream.Close()
		}
		return err
	})
	if !errors.Is(err, context.Canceled) {
		t.Errorf("应以取消结束，实际 %v", err)
	}
	gate.waitClosed(t, 5*time.Second)
}

// pausingReader 第一次读取后让服务器停止应答，之后的写入等不到应答。
type pausingReader struct {
	gate *sftpGate
	data []byte
}

func (r *pausingReader) Read(p []byte) (int, error) {
	if len(r.data) == 0 {
		return 0, io.EOF
	}
	n := copy(p, r.data)
	r.data = r.data[n:]
	r.gate.pause()
	return n, nil
}

// 上传写入中服务器停止应答：取消与超时都立即结束，打开的文件句柄在收尾时随 TCP 一起关闭。
func TestSFTPUploadInterrupted(t *testing.T) {
	t.Run("取消", func(t *testing.T) {
		gate := newSFTPGate(t)
		client, _ := gatedSFTPClient(t, gate, time.Minute, time.Minute)
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		time.AfterFunc(300*time.Millisecond, cancel)
		err := finishWithin(t, 5*time.Second, func() error {
			_, err := client.upload(ctx, &pausingReader{gate: gate, data: bytes.Repeat([]byte("x"), 1<<20)}, "d/a.txt", "", nil)
			return err
		})
		if !errors.Is(err, context.Canceled) {
			t.Errorf("上传应以取消结束，实际 %v", err)
		}
		gate.waitClosed(t, 5*time.Second)
	})
	t.Run("超时", func(t *testing.T) {
		gate := newSFTPGate(t)
		client, _ := gatedSFTPClient(t, gate, 300*time.Millisecond, time.Minute)
		err := finishWithin(t, 5*time.Second, func() error {
			_, err := client.upload(context.Background(), &pausingReader{gate: gate, data: bytes.Repeat([]byte("x"), 1<<20)},
				"d/a.txt", "", nil)
			return err
		})
		if err == nil || !strings.Contains(err.Error(), "SFTP 写入超时") {
			t.Errorf("上传应以写入超时结束，实际 %v", err)
		}
		gate.waitClosed(t, 5*time.Second)
	})
}

func TestSFTPClientConnectRefused(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := listener.Addr().(*net.TCPAddr).Port
	_ = listener.Close()
	client := newSFTPClient(1, ClientConfig{class: classOfStorage(enums.FileStorageSFTP), values: map[string]any{
		"basePath": "/tmp", "domain": "http://x", "host": "127.0.0.1", "port": int32(port), "username": "u", "password": "p",
	}})
	if _, err := client.open(context.Background(), "a.txt"); err == nil {
		t.Errorf("端口 %s 无服务应连接失败", strconv.Itoa(port))
	}
}
