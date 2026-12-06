package mail

import (
	"bufio"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"io"
	"math/big"
	"mime"
	"mime/multipart"
	"net"
	"net/mail"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeServer 进程内的最小 SMTP 服务端，按场景应答并记录收到的命令与邮件。
type fakeServer struct {
	t        *testing.T
	listener net.Listener
	tlsConf  *tls.Config
	implicit bool              // 隐式 TLS
	ehlo     []string          // EHLO 的扩展行
	reject   map[string]string // 命令前缀 → 应答（如 "RCPT" → "550 no such user"）
	stall    string            // 收到该命令前缀后不应答（模拟超时）

	mu       sync.Mutex
	commands []string
	data     string
	authUser string
	authPass string
	tlsUsed  bool
}

func newFakeServer(t *testing.T, conf func(*fakeServer)) *fakeServer {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	s := &fakeServer{t: t, listener: listener, ehlo: []string{"AUTH LOGIN PLAIN"}, reject: map[string]string{}}
	if conf != nil {
		conf(s)
	}
	t.Cleanup(func() { _ = listener.Close() })
	go s.serve()
	return s
}

func (s *fakeServer) port() int { return s.listener.Addr().(*net.TCPAddr).Port }

func (s *fakeServer) serve() {
	for {
		conn, err := s.listener.Accept()
		if err != nil {
			return
		}
		go s.handle(conn)
	}
}

func (s *fakeServer) handle(conn net.Conn) {
	defer conn.Close()
	if s.implicit {
		tlsConn := tls.Server(conn, s.tlsConf)
		if err := tlsConn.Handshake(); err != nil {
			return
		}
		conn = tlsConn
		s.mu.Lock()
		s.tlsUsed = true
		s.mu.Unlock()
	}
	reader := bufio.NewReader(conn)
	write := func(line string) { _, _ = io.WriteString(conn, line+"\r\n") }
	write("220 fake ESMTP")
	for {
		line, err := reader.ReadString('\n')
		if err != nil {
			return
		}
		line = strings.TrimRight(line, "\r\n")
		s.mu.Lock()
		s.commands = append(s.commands, line)
		s.mu.Unlock()
		verb := strings.ToUpper(strings.SplitN(line, " ", 2)[0])
		if s.stall != "" && strings.HasPrefix(strings.ToUpper(line), s.stall) {
			time.Sleep(2 * time.Second)
			return
		}
		if reply, ok := s.reject[verb]; ok {
			write(reply)
			continue
		}
		switch verb {
		case "EHLO":
			lines := append([]string{"fake"}, s.ehlo...)
			for i, item := range lines {
				sep := "-"
				if i == len(lines)-1 {
					sep = " "
				}
				write("250" + sep + item)
			}
		case "STARTTLS":
			write("220 ready")
			tlsConn := tls.Server(conn, s.tlsConf)
			if err := tlsConn.Handshake(); err != nil {
				return
			}
			conn = tlsConn
			reader = bufio.NewReader(conn)
			s.mu.Lock()
			s.tlsUsed = true
			s.ehlo = removeItem(s.ehlo, "STARTTLS")
			s.mu.Unlock()
		case "AUTH":
			fields := strings.Fields(line)
			switch strings.ToUpper(fields[1]) {
			case "PLAIN":
				raw, _ := base64.StdEncoding.DecodeString(fields[2])
				parts := strings.Split(string(raw), "\x00")
				s.setAuth(parts[1], parts[2])
			case "LOGIN":
				write("334 VXNlcm5hbWU6")
				user, _ := reader.ReadString('\n')
				write("334 UGFzc3dvcmQ6")
				pass, _ := reader.ReadString('\n')
				u, _ := base64.StdEncoding.DecodeString(strings.TrimSpace(user))
				p, _ := base64.StdEncoding.DecodeString(strings.TrimSpace(pass))
				s.setAuth(string(u), string(p))
			}
			write("235 ok")
		case "MAIL", "RCPT", "RSET", "NOOP":
			write("250 ok")
		case "DATA":
			write("354 go")
			var b strings.Builder
			for {
				l, err := reader.ReadString('\n')
				if err != nil {
					return
				}
				if l == ".\r\n" {
					break
				}
				b.WriteString(l)
			}
			s.mu.Lock()
			s.data = b.String()
			s.mu.Unlock()
			write("250 queued")
		case "QUIT":
			write("221 bye")
			return
		default:
			write("502 unknown")
		}
	}
}

func removeItem(list []string, item string) []string {
	out := []string{}
	for _, v := range list {
		if v != item {
			out = append(out, v)
		}
	}
	return out
}

func (s *fakeServer) setAuth(user, pass string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.authUser, s.authPass = user, pass
}

func (s *fakeServer) snapshot() (commands []string, data, user, pass string, tlsUsed bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string(nil), s.commands...), s.data, s.authUser, s.authPass, s.tlsUsed
}

// selfSigned 为 127.0.0.1 与 localhost 签一张自签名证书，返回服务端配置与信任它的根证书池。
func selfSigned(t *testing.T) (*tls.Config, *x509.CertPool) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{
		SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "fake smtp"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
		DNSNames: []string{"localhost"}, IPAddresses: []net.IP{net.ParseIP("127.0.0.1")},
		KeyUsage: x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		IsCA: true, BasicConstraintsValid: true,
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	pool.AddCert(cert)
	return &tls.Config{Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}}, pool
}

func testEnvelope() Envelope {
	return Envelope{
		FromName: "芋道 测试", From: "from@example.com", To: []string{"a@example.com", "b@example.com"},
		Cc: []string{"c@example.com"}, Bcc: []string{"secret@example.com"}, Subject: "标题 <b>&",
		HTML: "<p>你好，" + strings.Repeat("内容", 50) + "</p>", Date: time.Date(2026, 12, 6, 10, 0, 0, 0, time.UTC),
	}
}

func TestSendPlainWithLoginAuth(t *testing.T) {
	server := newFakeServer(t, nil)
	account := SMTPAccount{Host: "127.0.0.1", Port: server.port(), Username: "u", Password: "p@ss", TimeoutMillis: 2000}
	id, err := Send(context.Background(), SMTPOptions{LocalName: "test"}, account, testEnvelope())
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(id, "<") || !strings.HasSuffix(id, "@example.com>") {
		t.Fatalf("Message-ID %q", id)
	}
	commands, data, user, pass, tlsUsed := server.snapshot()
	if user != "u" || pass != "p@ss" || tlsUsed {
		t.Fatalf("认证 %q %q，TLS %v", user, pass, tlsUsed)
	}
	var rcpts []string
	for _, c := range commands {
		if strings.HasPrefix(c, "RCPT TO:") {
			rcpts = append(rcpts, c)
		}
	}
	if strings.Join(rcpts, "|") != "RCPT TO:<a@example.com>|RCPT TO:<b@example.com>|RCPT TO:<c@example.com>|RCPT TO:<secret@example.com>" {
		t.Fatalf("RCPT %q", rcpts)
	}
	if !strings.HasPrefix(commands[0], "EHLO test") || !strings.Contains(strings.Join(commands, "|"), "MAIL FROM:<from@example.com>") ||
		commands[len(commands)-1] != "QUIT" {
		t.Fatalf("命令 %q", commands)
	}
	message, err := mail.ReadMessage(strings.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	decoder := new(mime.WordDecoder)
	subject, _ := decoder.DecodeHeader(message.Header.Get("Subject"))
	from, _ := message.Header.AddressList("From")
	if subject != "标题 <b>&" || from[0].Name != "芋道 测试" || from[0].Address != "from@example.com" ||
		message.Header.Get("To") != "a@example.com, b@example.com" || message.Header.Get("Cc") != "c@example.com" ||
		message.Header.Get("Bcc") != "" || message.Header.Get("Message-ID") != id || strings.Contains(data, "secret@") {
		t.Fatalf("邮件头 %v", message.Header)
	}
	_, params, _ := mime.ParseMediaType(message.Header.Get("Content-Type"))
	part, err := multipart.NewReader(message.Body, params["boundary"]).NextPart()
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(base64.NewDecoder(base64.StdEncoding, part))
	if part.Header.Get("Content-Type") != "text/html; charset=UTF-8" || string(body) != testEnvelope().HTML {
		t.Fatalf("正文 %q %q", part.Header.Get("Content-Type"), body)
	}
}

func TestSendAuthMechanisms(t *testing.T) {
	for _, item := range []struct {
		ehlo []string
		want string
		err  string
	}{
		{[]string{"AUTH PLAIN"}, "AUTH PLAIN", ""},
		{[]string{"AUTH=LOGIN", "AUTH CRAM-MD5 LOGIN"}, "AUTH LOGIN", ""},
		{[]string{"SIZE 100"}, "", ""}, // 没有 AUTH 扩展：不认证
		{[]string{"AUTH CRAM-MD5"}, "", "SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证"},
	} {
		server := newFakeServer(t, func(s *fakeServer) { s.ehlo = item.ehlo })
		_, err := Send(context.Background(), SMTPOptions{}, SMTPAccount{Host: "127.0.0.1", Port: server.port(), Username: "u",
			Password: "p", TimeoutMillis: 2000}, testEnvelope())
		commands, _, _, _, _ := server.snapshot()
		var auth string
		for _, c := range commands {
			if strings.HasPrefix(c, "AUTH") {
				auth = strings.Join(strings.Fields(c)[:2], " ")
			}
		}
		if auth != item.want || (err == nil) != (item.err == "") || err != nil && err.Error() != item.err {
			t.Errorf("%v：认证 %q，错误 %v", item.ehlo, auth, err)
		}
	}
}

func TestSendStartTLSAndImplicitTLS(t *testing.T) {
	serverConf, pool := selfSigned(t)
	opts := SMTPOptions{RootCAs: pool}
	starttls := newFakeServer(t, func(s *fakeServer) {
		s.tlsConf = serverConf
		s.ehlo = []string{"STARTTLS", "AUTH PLAIN"}
	})
	account := SMTPAccount{Host: "127.0.0.1", Port: starttls.port(), Username: "u", Password: "p", StartTLS: true, TimeoutMillis: 3000}
	if _, err := Send(context.Background(), opts, account, testEnvelope()); err != nil {
		t.Fatal(err)
	}
	if _, _, user, _, tlsUsed := starttls.snapshot(); !tlsUsed || user != "u" {
		t.Fatalf("STARTTLS：TLS %v，认证 %q", tlsUsed, user)
	}
	// 没开 starttlsEnable：服务端支持也不升级
	plain := newFakeServer(t, func(s *fakeServer) {
		s.tlsConf = serverConf
		s.ehlo = []string{"STARTTLS", "AUTH PLAIN"}
	})
	account.Port, account.StartTLS = plain.port(), false
	if _, err := Send(context.Background(), opts, account, testEnvelope()); err != nil {
		t.Fatal(err)
	}
	if _, _, _, _, tlsUsed := plain.snapshot(); tlsUsed {
		t.Fatal("未开启 STARTTLS 时不应升级")
	}
	implicit := newFakeServer(t, func(s *fakeServer) {
		s.tlsConf = serverConf
		s.implicit = true
	})
	account = SMTPAccount{Host: "127.0.0.1", Port: implicit.port(), Username: "u", Password: "p", SSL: true, TimeoutMillis: 3000}
	if _, err := Send(context.Background(), opts, account, testEnvelope()); err != nil {
		t.Fatal(err)
	}
	if _, _, _, _, tlsUsed := implicit.snapshot(); !tlsUsed {
		t.Fatal("隐式 TLS 未生效")
	}
	// 不信任的证书：连接阶段失败
	untrusted := newFakeServer(t, func(s *fakeServer) {
		s.tlsConf = serverConf
		s.implicit = true
	})
	account.Port = untrusted.port()
	_, err := Send(context.Background(), SMTPOptions{}, account, testEnvelope())
	if err == nil || err.Error() != "SMTP 连接失败：服务器证书校验失败" {
		t.Fatalf("%v", err)
	}
}

func TestSendFailures(t *testing.T) {
	closed, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	closedPort := closed.Addr().(*net.TCPAddr).Port
	_ = closed.Close()
	cases := []struct {
		name string
		conf func(*fakeServer)
		port int
		want string
	}{
		{"拒绝连接", nil, closedPort, "SMTP 连接失败：服务器拒绝连接"},
		{"认证被拒", func(s *fakeServer) { s.reject["AUTH"] = "535 bad credentials" }, 0, "SMTP 认证失败：服务器永久拒绝，应答码 535"},
		{"收件人被拒", func(s *fakeServer) { s.reject["RCPT"] = "550 no such user" }, 0, "SMTP 投递失败：服务器永久拒绝，应答码 550"},
		{"暂时拒绝", func(s *fakeServer) { s.reject["MAIL"] = "451 try later" }, 0, "SMTP 投递失败：服务器暂时拒绝，应答码 451"},
		{"应答无法解析", func(s *fakeServer) { s.reject["EHLO"], s.reject["HELO"] = "hello", "hello" }, 0, "SMTP 连接失败：服务器应答无法解析"},
		{"DATA 超时", func(s *fakeServer) { s.stall = "DATA" }, 0, "SMTP 投递超时（500 毫秒）"},
	}
	for _, item := range cases {
		port := item.port
		if port == 0 {
			port = newFakeServer(t, item.conf).port()
		}
		_, err := Send(context.Background(), SMTPOptions{}, SMTPAccount{Host: "127.0.0.1", Port: port, Username: "u",
			Password: "p", TimeoutMillis: 500}, testEnvelope())
		if err == nil || err.Error() != item.want {
			t.Errorf("%s：%v，期望 %s", item.name, err, item.want)
		}
	}
}

func TestBuildMessageEncodesHeaders(t *testing.T) {
	env := testEnvelope()
	env.Subject = "a\r\nBcc: evil@example.com"
	env.FromName = ""
	data, err := buildMessage(env, "<id@example.com>")
	if err != nil {
		t.Fatal(err)
	}
	message, err := mail.ReadMessage(strings.NewReader(string(data)))
	if err != nil {
		t.Fatal(err)
	}
	if message.Header.Get("Bcc") != "" || message.Header.Get("From") != "<from@example.com>" {
		t.Fatalf("%v", message.Header)
	}
	if got := strconv.Quote(message.Header.Get("Subject")); !strings.Contains(got, "=?UTF-8?b?") && !strings.Contains(got, "=?UTF-8?B?") {
		t.Fatalf("主题含换行时应编码：%s", got)
	}
}
