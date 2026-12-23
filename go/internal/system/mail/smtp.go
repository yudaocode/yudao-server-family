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
	"net"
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

// maxSendDuration 一次发送（连接到 DATA 结束）的总时限，不小于单步时限。Java 只有每次读写的时限，收件人很多或服务端
// 每步都慢时总时长按往返次数累加；这里给后台发送设上限，到时关闭连接。
const maxSendDuration = 10 * time.Minute

// quitTimeout 邮件已被接收后等 QUIT 应答的上限（不超过单步时限）。
const quitTimeout = 5 * time.Second

// sendError 发送失败：只有本地阶段、归一化的原因与数值应答码，不含服务端回复原文与底层错误链。
type sendError struct {
	stage  string
	reason string
}

func (e *sendError) Error() string { return "SMTP " + e.stage + e.reason }

// Send 按 Hutool MailUtil.send（Angus Mail SMTPTransport）的流程投递一封 HTML 邮件，返回 Message-ID：连接（隐式 TLS 时
// 握手）→ EHLO → 服务端支持时 STARTTLS → 服务端声明 AUTH 或 AUTH=LOGIN 时认证（见 pickAuth）→ MAIL、RCPT（收件、抄送、
// 密送）、DATA → QUIT（失败不影响结果）。每一步按账号的 timeout 限时，整体不超过 maxSendDuration；ctx 结束时关闭连接。
func Send(ctx context.Context, opts SMTPOptions, account SMTPAccount, env Envelope) (string, error) {
	step := defaultStepTimeout
	if account.TimeoutMillis > 0 {
		step = time.Duration(account.TimeoutMillis) * time.Millisecond
	}
	ctx, cancel := context.WithTimeout(ctx, max(maxSendDuration, step))
	defer cancel()
	tlsConfig := &tls.Config{ServerName: account.Host, RootCAs: opts.RootCAs, MinVersion: tls.VersionTLS12}
	fail := func(stage string, err error) error {
		switch {
		case errors.Is(ctx.Err(), context.DeadlineExceeded):
			return &sendError{stage: stage, reason: fmt.Sprintf("超时（整体超过 %d 毫秒）", max(maxSendDuration, step).Milliseconds())}
		case ctx.Err() != nil:
			return &sendError{stage: stage, reason: "失败：发送已取消"}
		}
		return classify(stage, step, err)
	}

	dialer := net.Dialer{Timeout: step}
	raw, err := dialer.DialContext(ctx, "tcp", net.JoinHostPort(account.Host, strconv.Itoa(account.Port)))
	if err != nil {
		return "", fail("连接", err)
	}
	defer raw.Close()
	// 整体时限到或被取消时关闭连接，正在等待的读写立即返回
	stopClose := context.AfterFunc(ctx, func() { _ = raw.Close() })
	defer stopClose()
	deadline := func() {
		limit := time.Now().Add(step)
		if end, ok := ctx.Deadline(); ok && end.Before(limit) {
			limit = end
		}
		_ = raw.SetDeadline(limit)
	}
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
	hasAuth, mechanisms := client.Extension("AUTH")
	loginHack, _ := client.Extension("AUTH=LOGIN")
	if hasAuth || loginHack {
		auth, err := pickAuth(hasAuth, mechanisms, loginHack, account.Username, account.Password)
		if err != nil {
			return "", fail("认证", err)
		}
		deadline()
		if err := client.Auth(auth); err != nil {
			return "", fail("认证", err)
		}
	}
	messageID := newMessageID(localName(opts))
	data, err := buildMessage(env, messageID)
	if err != nil {
		return "", fail("投递", err)
	}
	deadline()
	if err := mailFrom(client, env.From); err != nil {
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
	// 邮件已被接收：QUIT 只短暂等待，失败不影响结果
	_ = raw.SetDeadline(time.Now().Add(min(step, quitTimeout)))
	_ = client.Quit()
	return messageID, nil
}

// mailFrom 发送 MAIL FROM，只带地址。client.Mail 在服务端声明扩展时会追加 BODY=8BITMIME、SMTPUTF8，Angus Mail 默认不带
// （实跑：output/opus56-go/mail-probe）。
func mailFrom(client *smtp.Client, from string) error {
	if strings.ContainsAny(from, "\r\n") {
		return errors.New("发件地址含换行")
	}
	id, err := client.Text.Cmd("MAIL FROM:<%s>", from)
	if err != nil {
		return err
	}
	client.Text.StartResponse(id)
	defer client.Text.EndResponse(id)
	_, _, err = client.Text.ReadResponse(250)
	return err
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

// pickAuth SMTPTransport#authenticate：按 LOGIN、PLAIN、DIGEST-MD5、NTLM 的顺序取第一个服务端支持的机制（XOAUTH2 默认
// 关闭），这里只实现前两种。服务端支持某机制指 AUTH 扩展的参数里有它（不区分大小写）；LOGIN 另外兼容只写成 `AUTH=LOGIN`
// 的旧服务端，但前提是也声明了 AUTH 扩展（SMTPTransport#supportsAuthentication 先判 AUTH 不存在就返回 false），只声明
// `AUTH=LOGIN` 时认证失败、不再投递（实跑：output/go/mail-smtp-probe）。与 JavaMail 一样，明文连接上也会认证
// （net/smtp 的 PlainAuth 只允许 TLS 或本机）。
func pickAuth(hasAuth bool, mechanisms string, loginHack bool, username, password string) (smtp.Auth, error) {
	if !hasAuth {
		return nil, errNoMechanism
	}
	offered := map[string]bool{}
	for _, item := range strings.Fields(strings.ToUpper(mechanisms)) {
		offered[item] = true
	}
	switch {
	case offered["LOGIN"] || loginHack:
		return &loginAuth{username: username, password: password}, nil
	case offered["PLAIN"]:
		return &plainAuth{username: username, password: password}, nil
	}
	return nil, errNoMechanism
}

// authError 认证过程中本地判定的失败，原因是固定文案。
type authError string

func (e authError) Error() string { return string(e) }

const (
	errNoMechanism     = authError("服务器没有声明 LOGIN 或 PLAIN 认证")
	errPlainChallenge  = authError("服务器对 PLAIN 认证要求继续应答")
	errLoginExtraReply = authError("LOGIN 认证的应答次数过多")
)

type plainAuth struct{ username, password string }

func (a *plainAuth) Start(*smtp.ServerInfo) (string, []byte, error) {
	return "PLAIN", []byte("\x00" + a.username + "\x00" + a.password), nil
}

// Next PLAIN 在首个命令里带上凭据；服务端再回 334 时终止认证（PlainAuthenticator#doAuth 抛「PLAIN asked for more」），
// 不发送空应答、不当作认证成功。
func (a *plainAuth) Next(_ []byte, more bool) ([]byte, error) {
	if more {
		return nil, errPlainChallenge
	}
	return nil, nil
}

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
	return nil, errLoginExtraReply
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
		authReason authError
		reason     = "网络错误"
	)
	switch {
	case errors.As(err, &authReason):
		reason = string(authReason)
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

// messageIDLimit 邮件日志 send_message_id 列的宽度（varchar(255)）。
const messageIDLimit = 255

// newMessageID `<随机串@本机名>`：与 JavaMail UniqueValue#getUniqueMessageIDValue 一样取本机名（EHLO 用的同一个，Java 为
// `<哈希.序号.毫秒@本机名>`）。本机名含字母、数字、`-`、`.` 以外的字符或总长超过 send_message_id 列宽时用 localhost，
// 避免服务端已接收而写库失败。
func newMessageID(host string) string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	id := hex.EncodeToString(b[:])
	if !messageIDHost(host) || len("<"+id+"@"+host+">") > messageIDLimit {
		host = "localhost"
	}
	return "<" + id + "@" + host + ">"
}

func messageIDHost(host string) bool {
	if host == "" {
		return false
	}
	for i := 0; i < len(host); i++ {
		c := host[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '-' || c == '.') {
			return false
		}
	}
	return true
}

// buildMessage 组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与
// 发件人名称按 RFC 2047 编码，From、To、Cc、Subject 按 JavaMail 的规则折行（header.go），密送不写进邮件头。
func buildMessage(env Envelope, messageID string) ([]byte, error) {
	var boundaryBytes [12]byte
	_, _ = rand.Read(boundaryBytes[:])
	boundary := "----=_Part_" + hex.EncodeToString(boundaryBytes[:])
	var b bytes.Buffer
	header := func(name, value string) { b.WriteString(name + ": " + value + "\r\n") }
	header("Date", env.Date.Format(time.RFC1123Z))
	header("From", addressList(len("From: "), []string{addressText(env.FromName, env.From)}))
	if len(env.To) > 0 {
		header("To", addressList(len("To: "), env.To))
	}
	if len(env.Cc) > 0 {
		header("Cc", addressList(len("Cc: "), env.Cc))
	}
	header("Message-ID", messageID)
	header("Subject", subjectHeader(env.Subject))
	header("MIME-Version", "1.0")
	header("Content-Type", "multipart/mixed; \r\n\tboundary=\""+boundary+`"`) // 与 Java 一样把 boundary 折到下一行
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
