package file

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/textproto"
	"strings"
	"time"
)

// activeFTP 使用控制连接的本地地址监听数据连接。jlaffaye/ftp 只提供被动传输。
type activeFTP struct {
	*textproto.Conn
	control net.Conn
	ctx     context.Context
}

func (a *activeFTP) command(expect int, verb, arg string) (int, error) {
	if strings.ContainsAny(arg, "\r\n") {
		return 0, fmt.Errorf("FTP %s 参数包含换行符", verb)
	}
	if err := a.PrintfLine("%s %s", verb, arg); err != nil {
		return 0, err
	}
	code, _, err := a.ReadResponse(expect)
	return code, err
}

func (a *activeFTP) login(user, password string) error {
	if _, _, err := a.ReadResponse(220); err != nil {
		return err
	}
	code, err := a.command(0, "USER", user)
	if err != nil {
		return err
	}
	switch code {
	case 230:
	case 331:
		if _, err := a.command(230, "PASS", password); err != nil {
			return err
		}
	default:
		return fmt.Errorf("FTP USER 返回 %d", code)
	}
	_, err = a.command(200, "TYPE", "I")
	return err
}

func (a *activeFTP) ChangeDir(dir string) error {
	_, err := a.command(250, "CWD", dir)
	return err
}

func (a *activeFTP) MakeDir(dir string) error {
	_, err := a.command(257, "MKD", dir)
	return err
}

func (a *activeFTP) Delete(path string) error {
	_, err := a.command(250, "DELE", path)
	return err
}

func (a *activeFTP) Quit() error {
	defer a.Close()
	return a.PrintfLine("QUIT")
}

func (a *activeFTP) dataConnection(verb, path string) (net.Conn, error) {
	local := a.control.LocalAddr().(*net.TCPAddr)
	listener, err := net.ListenTCP("tcp", &net.TCPAddr{IP: local.IP, Zone: local.Zone})
	if err != nil {
		return nil, err
	}
	defer listener.Close()
	stop := context.AfterFunc(a.ctx, func() { _ = listener.Close() })
	defer stop()
	port := listener.Addr().(*net.TCPAddr).Port
	if ip := local.IP.To4(); ip != nil {
		_, err = a.command(200, "PORT", fmt.Sprintf("%d,%d,%d,%d,%d,%d", ip[0], ip[1], ip[2], ip[3], port/256, port%256))
	} else {
		_, err = a.command(200, "EPRT", fmt.Sprintf("|2|%s|%d|", local.IP, port))
	}
	if err != nil {
		return nil, err
	}
	if _, err := a.command(1, verb, path); err != nil {
		return nil, err
	}
	if err := listener.SetDeadline(time.Now().Add(remoteIOTimeout)); err != nil {
		return nil, err
	}
	conn, err := listener.AcceptTCP()
	if err != nil {
		return nil, err
	}
	if !conn.RemoteAddr().(*net.TCPAddr).IP.Equal(a.control.RemoteAddr().(*net.TCPAddr).IP) {
		_ = conn.Close()
		return nil, fmt.Errorf("FTP 数据连接与控制连接来自不同地址")
	}
	return deadlineConn{Conn: conn, timeout: remoteIOTimeout}, nil
}

func (a *activeFTP) Stor(path string, source io.Reader) error {
	data, err := a.dataConnection("STOR", path)
	if err != nil {
		return err
	}
	stop := context.AfterFunc(a.ctx, func() { _ = data.Close() })
	defer stop()
	_, writeErr := io.Copy(data, source)
	closeErr := data.Close()
	if writeErr != nil {
		return writeErr
	}
	if closeErr != nil {
		return closeErr
	}
	_, _, err = a.ReadResponse(2)
	return err
}

func (a *activeFTP) Retr(path string) (io.ReadCloser, error) {
	data, err := a.dataConnection("RETR", path)
	if err != nil {
		return nil, err
	}
	return &activeFTPReader{Conn: data, session: a, stop: context.AfterFunc(a.ctx, func() { _ = data.Close() })}, nil
}

type activeFTPReader struct {
	net.Conn
	session *activeFTP
	stop    func() bool
}

// 数据 EOF 后仍要核对控制连接的最终应答，传输中断时不能把半个文件当作成功。
func (r *activeFTPReader) Read(p []byte) (int, error) {
	n, err := r.Conn.Read(p)
	if err == io.EOF && r.session != nil {
		_, _, result := r.session.ReadResponse(2)
		r.session = nil
		if result != nil {
			return n, result
		}
	}
	return n, err
}
func (r *activeFTPReader) Close() error {
	r.stop()
	return r.Conn.Close()
}
