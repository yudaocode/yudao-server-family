package mail

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/mail"
	"net/smtp"
	"net/textproto"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// SMTPOptions 发送的可替换项，零值即生产配置。
type SMTPOptions struct {
	// RootCAs TLS 信任的根证书，nil 时用系统信任库。
	RootCAs *x509.CertPool
	// LocalName EHLO 用的本机名，空时取主机名（取不到时为 localhost）。
	LocalName string
}

// SMTPAccount 发件账号（MailSendServiceImpl#buildMailAccount：总是开启认证）。
type SMTPAccount struct {
	Host          string
	Port          int
	Username      string
	Password      string
	SSL           bool // 隐式 TLS（mail.smtp.ssl.enable）
	StartTLS      bool // 服务端支持时升级（mail.smtp.starttls.enable，不强制）
	TimeoutMillis int  // 每一步的时限（毫秒），0 时 60 秒
}

// Envelope 一封邮件：密送只进 RCPT，不进邮件头。
type Envelope struct {
	FromName    string
	From        string
	To, Cc, Bcc []string
	Subject     string
	HTML        string
	Date        time.Time
}

// defaultStepTimeout 账号 timeout 为 0 时每一步的时限（Java 不限制，服务端不响应时后台线程一直挂起）。
const defaultStepTimeout = 60 * time.Second

// sendError 发送失败：只有本地阶段、归一化的原因与数值应答码，不含服务端回复原文与底层错误链。
type sendError struct {
	stage  string
	reason string
}

func (e *sendError) Error() string { return "SMTP " + e.stage + e.reason }

// Send 按 Hutool MailUtil.send（JavaMail SMTPTransport）的流程投递一封 HTML 邮件，返回 Message-ID：连接（隐式 TLS 时
// 握手）→ EHLO → 服务端支持时 STARTTLS → 服务端声明 AUTH 时认证（LOGIN 优先，其次 PLAIN）→ MAIL、RCPT（收件、抄送、
// 密送）、DATA → QUIT（失败只记调试日志）。每一步按账号的 timeout 限时。
func Send(ctx context.Context, opts SMTPOptions, account SMTPAccount, env Envelope) (string, error) {
	step := defaultStepTimeout
	if account.TimeoutMillis > 0 {
		step = time.Duration(account.TimeoutMillis) * time.Millisecond
	}
	tlsConfig := &tls.Config{ServerName: account.Host, RootCAs: opts.RootCAs, MinVersion: tls.VersionTLS12}
	fail := func(stage string, err error) error { return classify(stage, step, err) }

	dialer := net.Dialer{Timeout: step}
	raw, err := dialer.DialContext(ctx, "tcp", net.JoinHostPort(account.Host, strconv.Itoa(account.Port)))
	if err != nil {
		return "", fail("连接", err)
	}
	defer raw.Close()
	deadline := func() { _ = raw.SetDeadline(time.Now().Add(step)) }
	var conn net.Conn = raw
	deadline()
	if account.SSL {
		tlsConn := tls.Client(raw, tlsConfig)
		if err := tlsConn.HandshakeContext(ctx); err != nil {
			return "", fail("连接", err)
		}
		conn = tlsConn
	}
	client, err := smtp.NewClient(conn, account.Host)
	if err != nil {
		return "", fail("连接", err)
	}
	defer client.Close()
	deadline()
	if err := client.Hello(localName(opts)); err != nil {
		return "", fail("连接", err)
	}
	if !account.SSL && account.StartTLS {
		if ok, _ := client.Extension("STARTTLS"); ok {
			deadline()
			if err := client.StartTLS(tlsConfig); err != nil {
				return "", fail("STARTTLS ", err)
			}
		}
	}
	if ok, mechanisms := client.Extension("AUTH"); ok {
		auth, err := pickAuth(mechanisms, account.Username, account.Password)
		if err != nil {
			return "", fail("认证", err)
		}
		deadline()
		if err := client.Auth(auth); err != nil {
			return "", fail("认证", err)
		}
	}
	messageID := newMessageID(env.From)
	data, err := buildMessage(env, messageID)
	if err != nil {
		return "", fail("投递", err)
	}
	deadline()
	if err := client.Mail(env.From); err != nil {
		return "", fail("投递", err)
	}
	for _, list := range [][]string{env.To, env.Cc, env.Bcc} {
		for _, rcpt := range list {
			deadline()
			if err := client.Rcpt(rcpt); err != nil {
				return "", fail("投递", err)
			}
		}
	}
	deadline()
	writer, err := client.Data()
	if err != nil {
		return "", fail("投递", err)
	}
	if _, err := writer.Write(data); err != nil {
		return "", fail("投递", err)
	}
	if err := writer.Close(); err != nil {
		return "", fail("投递", err)
	}
	deadline()
	_ = client.Quit() // 邮件已被接收；QUIT 失败不影响结果
	return messageID, nil
}

func localName(opts SMTPOptions) string {
	if opts.LocalName != "" {
		return opts.LocalName
	}
	if name, err := os.Hostname(); err == nil && name != "" && !strings.ContainsAny(name, " \r\n") {
		return name
	}
	return "localhost"
}

// pickAuth JavaMail 的认证机制顺序是 LOGIN、PLAIN、DIGEST-MD5、NTLM、XOAUTH2；这里只实现前两种。与 JavaMail 一样，
// 明文连接上也会认证（net/smtp 的 PlainAuth 只允许 TLS 或本机）。
func pickAuth(mechanisms, username, password string) (smtp.Auth, error) {
	offered := map[string]bool{}
	for _, item := range strings.Fields(strings.ToUpper(mechanisms)) {
		offered[item] = true
	}
	switch {
	case offered["LOGIN"]:
		return &loginAuth{username: username, password: password}, nil
	case offered["PLAIN"]:
		return &plainAuth{username: username, password: password}, nil
	}
	return nil, errNoMechanism
}

var errNoMechanism = errors.New("服务器没有声明 LOGIN 或 PLAIN 认证")

type plainAuth struct{ username, password string }

func (a *plainAuth) Start(*smtp.ServerInfo) (string, []byte, error) {
	return "PLAIN", []byte("\x00" + a.username + "\x00" + a.password), nil
}

func (a *plainAuth) Next([]byte, bool) ([]byte, error) { return nil, nil }

type loginAuth struct {
	username, password string
	step               int
}

func (a *loginAuth) Start(*smtp.ServerInfo) (string, []byte, error) {
	a.step = 0
	return "LOGIN", nil, nil
}

func (a *loginAuth) Next(_ []byte, more bool) ([]byte, error) {
	if !more {
		return nil, nil
	}
	a.step++
	switch a.step {
	case 1:
		return []byte(a.username), nil
	case 2:
		return []byte(a.password), nil
	}
	return nil, errors.New("LOGIN 认证的应答次数过多")
}

// classify 把底层错误归一成「阶段 + 原因」。
func classify(stage string, step time.Duration, err error) error {
	var netErr net.Error
	if errors.As(err, &netErr) && netErr.Timeout() || errors.Is(err, context.DeadlineExceeded) {
		return &sendError{stage: stage, reason: fmt.Sprintf("超时（%d 毫秒）", step.Milliseconds())}
	}
	var protoErr *textproto.Error
	if errors.As(err, &protoErr) {
		kind := "服务器应答异常"
		switch protoErr.Code / 100 {
		case 4:
			kind = "服务器暂时拒绝"
		case 5:
			kind = "服务器永久拒绝"
		}
		return &sendError{stage: stage, reason: fmt.Sprintf("失败：%s，应答码 %d", kind, protoErr.Code)}
	}
	var (
		parseErr   textproto.ProtocolError
		dnsErr     *net.DNSError
		certErr    *tls.CertificateVerificationError
		unknownCA  x509.UnknownAuthorityError
		hostErr    x509.HostnameError
		recordErr  tls.RecordHeaderError
		tlsAlert   tls.AlertError
		opErr      *net.OpError
		reason     = "网络错误"
		authReason = errors.Is(err, errNoMechanism)
	)
	switch {
	case authReason:
		reason = "服务器没有声明 LOGIN 或 PLAIN 认证"
	case errors.As(err, &parseErr):
		reason = "服务器应答无法解析"
	case errors.As(err, &dnsErr):
		reason = "无法解析服务器地址"
	case errors.As(err, &certErr), errors.As(err, &unknownCA), errors.As(err, &hostErr):
		reason = "服务器证书校验失败"
	case errors.As(err, &recordErr), errors.As(err, &tlsAlert):
		reason = "TLS 握手失败"
	case errors.Is(err, syscall.ECONNREFUSED):
		reason = "服务器拒绝连接"
	case errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF), errors.Is(err, syscall.ECONNRESET):
		reason = "连接被服务器关闭"
	case errors.As(err, &opErr) && opErr.Op == "dial":
		reason = "无法连接服务器"
	}
	return &sendError{stage: stage, reason: "失败：" + reason}
}

// newMessageID `<随机串@发件邮箱域名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`）。
func newMessageID(from string) string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	domain := "localhost"
	if at := strings.LastIndexByte(from, '@'); at >= 0 && at+1 < len(from) {
		domain = from[at+1:]
	}
	return "<" + hex.EncodeToString(b[:]) + "@" + domain + ">"
}

// buildMessage 组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与
// 发件人名称按 RFC 2047 编码，密送不写进邮件头。
func buildMessage(env Envelope, messageID string) ([]byte, error) {
	var boundaryBytes [12]byte
	_, _ = rand.Read(boundaryBytes[:])
	boundary := "----=_Part_" + hex.EncodeToString(boundaryBytes[:])
	var b bytes.Buffer
	header := func(name, value string) { b.WriteString(name + ": " + value + "\r\n") }
	header("Date", env.Date.Format(time.RFC1123Z))
	from := mail.Address{Name: env.FromName, Address: env.From}
	header("From", from.String())
	if len(env.To) > 0 {
		header("To", strings.Join(env.To, ", "))
	}
	if len(env.Cc) > 0 {
		header("Cc", strings.Join(env.Cc, ", "))
	}
	header("Message-ID", messageID)
	header("Subject", mime.BEncoding.Encode("UTF-8", env.Subject))
	header("MIME-Version", "1.0")
	header("Content-Type", `multipart/mixed; boundary="`+boundary+`"`)
	b.WriteString("\r\n--" + boundary + "\r\n")
	header("Content-Type", "text/html; charset=UTF-8")
	header("Content-Transfer-Encoding", "base64")
	b.WriteString("\r\n")
	encoded := base64.StdEncoding.EncodeToString([]byte(env.HTML))
	for len(encoded) > 76 {
		b.WriteString(encoded[:76] + "\r\n")
		encoded = encoded[76:]
	}
	if encoded != "" {
		b.WriteString(encoded + "\r\n")
	}
	b.WriteString("--" + boundary + "--\r\n")
	return b.Bytes(), nil
}
