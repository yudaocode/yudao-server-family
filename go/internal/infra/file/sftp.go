package file

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
)

const (
	// sftpCopyBuffer 上传时每次读取、写入的长度，一次写入占用一个 10 秒的读写时限。
	sftpCopyBuffer = 256 * 1024
	// sftpCloseTimeout 收尾（关闭文件句柄、SFTP 子系统、SSH 与 TCP）共用的上限，上传、下载、删除相同：pkg/sftp 关闭时要等
	// 服务器关掉通道，服务器不应答时会一直等，到时直接关闭 TCP。
	sftpCloseTimeout = 3 * time.Second
)

// sftpClient SftpFileClient：文件写在 `basePath/path`，远程路径固定用 `/`。
//
// 每次操作新建一条 SSH 连接与 SFTP 子系统（连接、认证、操作、关闭），不复用：每次请求本来就按配置新建客户端，没有可共享
// 的长期对象；Java 为文件流另开同一会话下的独立通道，因为 JSch 的 ChannelSftp 不是线程安全的，pkg/sftp 的 Client 虽然
// 并发安全，但连接的生命周期要跟着配置变更与失效重连，每次新建最简单、没有失效连接，代价是每次多一次握手与认证。
type sftpClient struct {
	noPresign
	configID int64
	basePath string
	domain   string
	host     string
	port     int
	username string
	password string
	// ioTimeout、closeTimeout 为 0 时取 remoteIOTimeout、sftpCloseTimeout，只有测试改短
	ioTimeout    time.Duration
	closeTimeout time.Duration
}

func newSFTPClient(configID int64, config ClientConfig) fileClient {
	port, _ := config.integer("port")
	return sftpClient{configID: configID, basePath: config.str("basePath"), domain: config.str("domain"),
		host: config.str("host"), port: int(port), username: config.str("username"), password: config.str("password")}
}

func (c sftpClient) id() int64 { return c.configID }

// 连接被异步关闭的原因
const (
	sftpAbortTimeout int32 = iota + 1
	sftpAbortCanceled
)

// sftpSession 一条 SFTP 连接。
//
// 所有权：ssh、client 只由持有者读写与释放，connect 返回之前是 connect，之后是调用方（upload、delete 或下载流）；
// 异步的一方（请求 ctx 取消的回调、单次操作的计时器、收尾的计时器）只调用 abort：记下原因、关闭创建后不再改变的 raw。
// 关闭 TCP 后，SSH 的读循环退出并关闭全部通道，pkg/sftp 等待中的请求与关闭随之返回，持有者再完成释放。
type sftpSession struct {
	ctx          context.Context
	raw          net.Conn
	ioTimeout    time.Duration
	closeTimeout time.Duration
	reason       atomic.Int32
	stopCtx      func() bool

	ssh         *ssh.Client
	client      *sftp.Client
	releaseOnce sync.Once
}

// connect 连接并用密码认证，连接与握手共 3 秒；不校验服务器的主机密钥（与 Java 一致：hutool 的 JschUtil 把
// StrictHostKeyChecking 设为 no）。认证方式先密码、再键盘交互（所有提问都回答密码，JSch 的 UserInfo 同样处理）。
// 拨号成功后 ctx 取消即关闭 TCP（握手、初始化子系统与之后的操作都会随之失败）；失败时已释放连接。
func (c sftpClient) connect(ctx context.Context) (*sftpSession, error) {
	addr := net.JoinHostPort(c.host, strconv.Itoa(c.port))
	raw, err := (&net.Dialer{Timeout: remoteConnectTimeout}).DialContext(ctx, "tcp", addr)
	if err != nil {
		return nil, fmt.Errorf("连接 SFTP 服务器失败: %w", err)
	}
	session := &sftpSession{ctx: ctx, raw: raw, ioTimeout: c.ioTimeout, closeTimeout: c.closeTimeout}
	if session.ioTimeout <= 0 {
		session.ioTimeout = remoteIOTimeout
	}
	if session.closeTimeout <= 0 {
		session.closeTimeout = sftpCloseTimeout
	}
	session.stopCtx = context.AfterFunc(ctx, func() { session.abort(sftpAbortCanceled) })
	config := &ssh.ClientConfig{
		User: c.username,
		Auth: []ssh.AuthMethod{
			ssh.Password(c.password),
			ssh.KeyboardInteractive(func(_, _ string, questions []string, _ []bool) ([]string, error) {
				answers := make([]string, len(questions))
				for i := range answers {
					answers[i] = c.password
				}
				return answers, nil
			}),
		},
		// 与 Java 一致，不校验主机指纹：中间人可以冒充服务器，记入 go/AGENTS.md 第 13 节
		HostKeyCallback: ssh.InsecureIgnoreHostKey(),
	}
	_ = raw.SetDeadline(time.Now().Add(remoteConnectTimeout))
	sshConn, channels, requests, err := ssh.NewClientConn(raw, addr, config)
	if err != nil {
		session.release(nil)
		if interrupted := session.interrupted("连接"); interrupted != nil {
			return nil, interrupted
		}
		return nil, fmt.Errorf("SSH 连接或认证失败: %w", err)
	}
	_ = raw.SetDeadline(time.Time{})
	session.ssh = ssh.NewClient(sshConn, channels, requests)
	err = session.run("初始化 SFTP 子系统", func() error {
		client, err := sftp.NewClient(session.ssh)
		session.client = client
		return err
	})
	if err != nil {
		session.release(nil)
		return nil, err
	}
	return session, nil
}

// abort 异步的一方唯一可调用的方法：记下第一个原因（reason 为 0 时不记），关闭 TCP。可并发、可重复调用。
func (s *sftpSession) abort(reason int32) {
	if reason != 0 {
		s.reason.CompareAndSwap(0, reason)
	}
	_ = s.raw.Close()
}

// interrupted 连接已因超时或取消被关闭时返回对应的错误，否则返回 nil。
func (s *sftpSession) interrupted(operation string) error {
	switch s.reason.Load() {
	case sftpAbortTimeout:
		return fmt.Errorf("SFTP %s超时（%s）", operation, s.ioTimeout)
	case sftpAbortCanceled:
		return fmt.Errorf("SFTP %s已取消: %w", operation, context.Cause(s.ctx))
	}
	return nil
}

// run 由持有者执行一次远程操作，超过 ioTimeout（SO_TIMEOUT：每次读或写等待的上限；pkg/sftp 没有逐次读写时限）没有完成
// 时关闭 TCP 使它失败。连接已被关闭时直接返回超时或取消的错误。
func (s *sftpSession) run(operation string, fn func() error) error {
	if err := s.interrupted(operation); err != nil {
		return err
	}
	timer := time.AfterFunc(s.ioTimeout, func() { s.abort(sftpAbortTimeout) })
	err := fn()
	timer.Stop()
	if interrupted := s.interrupted(operation); interrupted != nil {
		return interrupted
	}
	return err
}

// release 由持有者释放连接，只执行一次：依次关闭 file（非 nil 时）、SFTP 子系统、SSH 与 TCP，共用 closeTimeout；
// 服务器不应答而到时，由计时器关闭 TCP，阻塞中的关闭随之返回。最后解除 ctx 的回调（收尾期间 ctx 取消同样立即关闭 TCP）。
func (s *sftpSession) release(file *sftp.File) {
	s.releaseOnce.Do(func() {
		timer := time.AfterFunc(s.closeTimeout, func() { s.abort(0) })
		if file != nil {
			_ = file.Close()
		}
		if s.client != nil {
			_ = s.client.Close()
		}
		if s.ssh != nil {
			_ = s.ssh.Close()
		}
		_ = s.raw.Close()
		timer.Stop()
		s.stopCtx()
	})
}

// upload SftpFileClient#upload：先创建父目录，再写入，同名文件截断后覆盖（JSch 的 OVERWRITE 模式）。
func (c sftpClient) upload(ctx context.Context, content io.Reader, path, _ string, _ *int64) (string, error) {
	filePath, dir, _ := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return "", err
	}
	// 中途失败时还开着的文件句柄随连接一起在收尾时限内关闭；正常写完的已在下面关闭
	var file *sftp.File
	defer func() { session.release(file) }()
	if err := session.run("创建目录", func() error { return session.client.MkdirAll(dir) }); err != nil {
		return "", fmt.Errorf("创建目录 (%s) 失败: %w", dir, err)
	}
	err = session.run("打开文件", func() (err error) {
		file, err = session.client.OpenFile(filePath, os.O_WRONLY|os.O_CREATE|os.O_TRUNC)
		return err
	})
	if err != nil {
		return "", fmt.Errorf("上传文件到目标目录 (%s) 失败: %w", filePath, err)
	}
	buffer := make([]byte, sftpCopyBuffer)
	for {
		n, readErr := content.Read(buffer)
		if n > 0 {
			if err := session.run("写入", func() error { _, err := file.Write(buffer[:n]); return err }); err != nil {
				return "", fmt.Errorf("上传文件到目标目录 (%s) 失败: %w", filePath, err)
			}
		}
		if errors.Is(readErr, io.EOF) {
			break
		}
		if readErr != nil {
			if interrupted := session.interrupted("读取上传内容"); interrupted != nil {
				return "", interrupted
			}
			return "", readErr
		}
	}
	// 关闭文件句柄等服务器确认写入完成，算作上传的一部分，按一次读写限时；失败时句柄已作废，不再重复关闭
	closing := file
	file = nil
	if err := session.run("关闭文件", closing.Close); err != nil {
		return "", fmt.Errorf("上传文件到目标目录 (%s) 失败: %w", filePath, err)
	}
	return formatFileURL(c.domain, c.configID, path), nil
}

// delete SftpFileClient#delete（hutool Sftp#delFile 即 ChannelSftp#rm）：文件不存在或是目录时 Java 抛异常，这里同样返回错误。
func (c sftpClient) delete(ctx context.Context, path string) error {
	filePath, _, _ := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return err
	}
	defer session.release(nil)
	return session.run("删除文件", func() error {
		info, err := session.client.Stat(filePath)
		if err != nil {
			return fmt.Errorf("删除文件 (%s) 失败: %w", filePath, err)
		}
		if info.IsDir() {
			return fmt.Errorf("删除文件 (%s) 失败: 是目录", filePath)
		}
		return session.client.Remove(filePath)
	})
}

// open SftpFileClient#getStream：文件不存在时 JSch 的 `get` 抛 SftpException（Java 包成 JschRuntimeException，不返回
// null），所以这里同样返回错误，下载接口按系统异常处理，不是 404。流读完关闭时断开连接。
func (c sftpClient) open(ctx context.Context, path string) (io.ReadCloser, error) {
	filePath, _, _ := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return nil, err
	}
	var file *sftp.File
	err = session.run("打开文件", func() error {
		info, err := session.client.Stat(filePath)
		if err != nil {
			return err
		}
		if info.IsDir() {
			return errors.New("是目录")
		}
		file, err = session.client.Open(filePath)
		return err
	})
	if err != nil {
		session.release(file)
		return nil, fmt.Errorf("读取文件 (%s) 失败: %w", filePath, err)
	}
	return &sftpStream{file: file, session: session}, nil
}

// sftpStream 下载流，连接的持有者：每次读取限时 10 秒；Close 在收尾时限内关闭文件与连接，可重复调用。
// 与一般的 io.ReadCloser 相同，Read 与 Close 由同一个调用方先后调用，不并发；请求 ctx 取消时只经 abort 关闭 TCP。
type sftpStream struct {
	file    *sftp.File
	session *sftpSession
}

func (s *sftpStream) Read(p []byte) (n int, err error) {
	err = s.session.run("读取", func() (err error) {
		n, err = s.file.Read(p)
		return err
	})
	return n, err
}

func (s *sftpStream) Close() error {
	s.session.release(s.file)
	return nil
}
