package file

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/textproto"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/jlaffaye/ftp"
)

const (
	// remoteConnectTimeout FtpFileClient、SftpFileClient#CONNECTION_TIMEOUT：连接超时 3 秒。
	remoteConnectTimeout = 3 * time.Second
	// remoteIOTimeout FtpFileClient、SftpFileClient#SO_TIMEOUT：读写超时 10 秒。
	remoteIOTimeout = 10 * time.Second

	// ftpStatusFileUnavailable FTPReply.FILE_UNAVAILABLE：文件或目录不存在、不可用。
	ftpStatusFileUnavailable = 550
)

// ftpClient FtpFileClient：文件写在 `basePath/path`。
//
// 每次操作新建一条连接（连接、登录、操作、QUIT），不复用：FTP 的控制连接一次只能处理一条命令、数据传输期间还占着
// 控制连接的应答，不是并发安全的；Java 的共享连接要靠 synchronized 与 reconnectIfTimeout，文件流读写另开独立连接，而
// 这里每次请求本来就按配置新建客户端、没有可共享的长期对象，每次新建既并发安全又没有失效连接要处理，代价是每次多一次
// TCP 与登录往返。
type ftpClient struct {
	noPresign
	configID int64
	basePath string
	domain   string
	host     string
	port     int
	username string
	password string
	active   bool
}

// newFTPClient FtpFileClient#doInit：连接模式按 hutool FtpMode.valueOf 精确匹配 Active、Passive，其它值报错。
func newFTPClient(configID int64, config ClientConfig) (fileClient, error) {
	mode := config.str("mode")
	switch mode {
	case "Passive", "Active":
	default:
		return nil, fmt.Errorf("No enum constant cn.hutool.extra.ftp.FtpMode.%s", mode)
	}
	port, _ := config.integer("port")
	return ftpClient{active: mode == "Active", configID: configID, basePath: config.str("basePath"), domain: config.str("domain"),
		host: config.str("host"), port: int(port), username: config.str("username"), password: config.str("password")}, nil
}

func (c ftpClient) id() int64 { return c.configID }

// remotePath FtpFileClient#getFilePath：`basePath/path`，目录部分以 `/` 结尾（`StrUtil.removeSuffix(filePath, fileName)`），
// 文件名取最后一段。
func remotePath(basePath, path string) (filePath, dir, name string) {
	filePath = basePath + "/" + path
	name = getName(filePath)
	return filePath, strings.TrimSuffix(filePath, name), name
}

// deadlineConn 每次读、写前把截止时间设为 10 秒之后（SO_TIMEOUT：一次读或写等待的上限，不是整个传输的上限）。
type deadlineConn struct {
	net.Conn
	timeout time.Duration
}

func (c deadlineConn) Read(p []byte) (int, error) {
	if err := c.Conn.SetDeadline(time.Now().Add(c.timeout)); err != nil {
		return 0, err
	}
	return c.Conn.Read(p)
}

func (c deadlineConn) Write(p []byte) (int, error) {
	if err := c.Conn.SetDeadline(time.Now().Add(c.timeout)); err != nil {
		return 0, err
	}
	return c.Conn.Write(p)
}

// ftpConnection 主动和被动模式的文件操作。目录切换与 550 映射沿用相同的业务逻辑。
type ftpConnection interface {
	ChangeDir(string) error
	MakeDir(string) error
	Delete(string) error
	Stor(string, io.Reader) error
	Retr(string) (io.ReadCloser, error)
	Quit() error
}

type passiveFTP struct{ *ftp.ServerConn }

func (p passiveFTP) Retr(path string) (io.ReadCloser, error) {
	return p.ServerConn.Retr(path)
}

// ftpSession 一条已登录的 FTP 连接。
type ftpSession struct {
	conn ftpConnection
	// control 控制连接，ctx 取消时关闭它以中断阻塞的读写
	control net.Conn
	stop    func() bool
}

// connect 连接并登录（被动模式、二进制传输、控制连接按 UTF-8，jlaffaye/ftp 登录后自动设置）。连接 3 秒、每次读写 10 秒。
// ctx 取消时关闭连接。
func (c ftpClient) connect(ctx context.Context) (*ftpSession, error) {
	session := &ftpSession{}
	dialer := net.Dialer{Timeout: remoteConnectTimeout}
	// 控制连接与被动模式的数据连接都经这个函数建立
	dial := func(network, address string) (net.Conn, error) {
		raw, err := dialer.DialContext(ctx, network, address)
		if err != nil {
			return nil, err
		}
		if session.control == nil {
			session.control = raw
		}
		return deadlineConn{Conn: raw, timeout: remoteIOTimeout}, nil
	}
	address := net.JoinHostPort(c.host, strconv.Itoa(c.port))
	if c.active {
		control, err := dial("tcp", address)
		if err != nil {
			return nil, fmt.Errorf("连接 FTP 服务器失败: %w", err)
		}
		session.stop = context.AfterFunc(ctx, func() { _ = control.Close() })
		conn := &activeFTP{Conn: textproto.NewConn(control), control: control, ctx: ctx}
		if err := conn.login(c.username, c.password); err != nil {
			session.stop()
			_ = conn.Close()
			return nil, fmt.Errorf("登录 FTP 服务器失败: %w", err)
		}
		session.conn = conn
		return session, nil
	}
	conn, err := ftp.Dial(address, ftp.DialWithDialFunc(dial))
	if err != nil {
		return nil, fmt.Errorf("连接 FTP 服务器失败: %w", err)
	}
	session.conn = passiveFTP{conn}
	session.stop = context.AfterFunc(ctx, func() { _ = session.control.Close() })
	if err := conn.Login(c.username, c.password); err != nil {
		session.close()
		return nil, fmt.Errorf("登录 FTP 服务器失败: %w", err)
	}
	return session, nil
}

func (s *ftpSession) close() {
	s.stop()
	_ = s.conn.Quit()
}

// notFoundReply 应答码 550。
func notFoundReply(err error) bool {
	var reply *textproto.Error
	return errors.As(err, &reply) && reply.Code == ftpStatusFileUnavailable
}

// upload FtpFileClient#upload：逐级进入目录（不存在则创建），再按文件名写入，同名文件覆盖。
func (c ftpClient) upload(ctx context.Context, content io.Reader, path, _ string, _ *int64) (string, error) {
	filePath, dir, name := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return "", err
	}
	defer session.close()
	if err := ftpMkdirs(session.conn, dir); err != nil {
		return "", fmt.Errorf("上传文件到目标目录 (%s) 失败: %w", filePath, err)
	}
	if err := session.conn.Stor(name, content); err != nil {
		return "", fmt.Errorf("上传文件到目标目录 (%s) 失败: %w", filePath, err)
	}
	return formatFileURL(c.domain, c.configID, path), nil
}

// ftpDirSeparators hutool Ftp#mkDirs 切分目录用的 `[\\/]+`。
var ftpDirSeparators = regexp.MustCompile(`[\\/]+`)

// splitDirs 模拟 Java `StrUtil.trim(dir).split("[\\\\/]+")`：结尾的空串被去掉，开头的空串（绝对路径）保留。
// 去首尾空白按 hutool（U+FEFF、U+3164 等去掉，U+0085 保留），不是 strings.TrimSpace。
func splitDirs(dir string) []string {
	parts := ftpDirSeparators.Split(hutoolTrim(dir), -1)
	if len(parts) == 1 {
		// Java 没有匹配时原样返回，不去掉空串
		return parts
	}
	for len(parts) > 0 && parts[len(parts)-1] == "" {
		parts = parts[:len(parts)-1]
	}
	return parts
}

// ftpMkdirs hutool Ftp#mkDirs + cd：绝对路径先进入根目录，逐级进入，进不去就创建后再进入；创建失败（例如并发上传已经
// 建好）不单独报错，以随后能否进入为准。结束时当前目录就是 dir。
func ftpMkdirs(conn ftpConnection, dir string) error {
	parts := splitDirs(dir)
	if len(parts) > 0 && parts[0] == "" {
		if err := conn.ChangeDir("/"); err != nil {
			return err
		}
	}
	for _, part := range parts {
		if part == "" {
			continue
		}
		if conn.ChangeDir(part) == nil {
			continue
		}
		_ = conn.MakeDir(part)
		if err := conn.ChangeDir(part); err != nil {
			return err
		}
	}
	return nil
}

// delete FtpFileClient#delete（hutool Ftp#delFile）：进入文件所在目录，进不去时报错；DELE 被服务器拒绝（含文件不存在）时
// hutool 的 `deleteFile` 只返回 false、不抛异常，所以不报错，只有连接类错误才返回。
func (c ftpClient) delete(ctx context.Context, path string) error {
	filePath, dir, name := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return err
	}
	defer session.close()
	if err := session.conn.ChangeDir(dir); err != nil {
		return fmt.Errorf("Can not change dir [%s] to delete file [%s]: %w", dir, filePath, err)
	}
	if err := session.conn.Delete(name); err != nil {
		var reply *textproto.Error
		if errors.As(err, &reply) {
			return nil
		}
		return err
	}
	return nil
}

// open FtpFileClient#getStream：目录或文件不存在（应答码 550）返回 nil，下载接口按 404；其它失败返回错误。流读完（或提前
// 关闭）时结束传输并断开连接。
func (c ftpClient) open(ctx context.Context, path string) (io.ReadCloser, error) {
	filePath, dir, name := remotePath(c.basePath, path)
	session, err := c.connect(ctx)
	if err != nil {
		return nil, err
	}
	if err := session.conn.ChangeDir(dir); err != nil {
		session.close()
		if notFoundReply(err) {
			return nil, nil
		}
		return nil, fmt.Errorf("切换到目录 (%s) 失败: %w", dir, err)
	}
	response, err := session.conn.Retr(name)
	if err != nil {
		session.close()
		if notFoundReply(err) {
			return nil, nil
		}
		return nil, fmt.Errorf("读取文件 (%s) 失败: %w", filePath, err)
	}
	return &ftpStream{response: response, session: session}, nil
}

// ftpStream 下载流：关闭时先结束数据连接，再退出登录、断开控制连接。
type ftpStream struct {
	response io.ReadCloser
	session  *ftpSession
}

func (s *ftpStream) Read(p []byte) (int, error) { return s.response.Read(p) }

func (s *ftpStream) Close() error {
	// 没读完就关闭时服务器可能回 426，Java 的 completePendingCommand 结果同样不检查，只关心资源释放
	_ = s.response.Close()
	s.session.close()
	return nil
}
