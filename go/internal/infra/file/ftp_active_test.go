package file

import (
	"bytes"
	"fmt"
	"io"
	"net"
	"net/textproto"
	"strings"
	"testing"
	"time"
)

// TestFTPActiveTransfer 用本机 FTP 控制连接解析 PORT 并回连，实际传输二进制数据。
func TestFTPActiveTransfer(t *testing.T) {
	for _, op := range []string{"STOR", "RETR", "RETR-426", "RETR-550"} {
		t.Run(op, func(t *testing.T) {
			listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
			if err != nil {
				t.Fatal(err)
			}
			defer listener.Close()
			content := []byte{0, 1, 2, 3, 128, 255}
			done := make(chan error, 1)
			go func() {
				conn, err := listener.AcceptTCP()
				if err == nil {
					defer conn.Close()
					err = serveActiveFTP(conn, op, content)
				}
				done <- err
			}()
			client := ftpClient{active: true, host: "127.0.0.1", port: listener.Addr().(*net.TCPAddr).Port, username: "user", password: "pass", basePath: "/files"}
			if op == "STOR" {
				if _, err := client.upload(t.Context(), bytes.NewReader(content), "测试.bin", "", nil); err != nil {
					t.Fatal(err)
				}
			} else {
				stream, err := client.open(t.Context(), "测试.bin")
				if err != nil {
					t.Fatal(err)
				}
				if op == "RETR-550" {
					if stream != nil {
						t.Fatal("文件不存在时应返回 nil")
					}
				} else {
					data, err := io.ReadAll(stream)
					if closeErr := stream.Close(); closeErr != nil {
						t.Fatal(closeErr)
					}
					if (err != nil) != (op == "RETR-426") || !bytes.Equal(data, content) {
						t.Fatalf("读取 %x，错误 %v", data, err)
					}
				}
			}
			if err := <-done; err != nil {
				t.Fatal(err)
			}
		})
	}
}

func serveActiveFTP(conn net.Conn, op string, content []byte) error {
	if err := conn.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		return err
	}
	control := textproto.NewConn(conn)
	if err := control.PrintfLine("220 ready"); err != nil {
		return err
	}
	port := 0
	for {
		line, err := control.ReadLine()
		if err != nil {
			return err
		}
		verb, arg, _ := strings.Cut(line, " ")
		reply := "200 OK"
		switch verb {
		case "USER":
			reply = "331 Password"
		case "PASS":
			reply = "230 Login"
		case "TYPE":
			if arg != "I" {
				return fmt.Errorf("未使用二进制模式")
			}
		case "CWD":
			reply = "250 Directory"
		case "PORT":
			var hi, lo int
			if _, err := fmt.Sscanf(arg, "127,0,0,1,%d,%d", &hi, &lo); err != nil {
				return err
			}
			port = hi*256 + lo
		case "STOR", "RETR":
			if port == 0 || arg != "测试.bin" || !strings.HasPrefix(op, verb) {
				return fmt.Errorf("数据请求不符 %q", line)
			}
			if op == "RETR-550" {
				reply = "550 Missing"
				break
			}
			if err := control.PrintfLine("150 Data"); err != nil {
				return err
			}
			data, err := net.DialTCP("tcp4", nil, &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1), Port: port})
			if err != nil {
				return err
			}
			if verb == "STOR" {
				var got []byte
				got, err = io.ReadAll(data)
				if err == nil && !bytes.Equal(got, content) {
					err = fmt.Errorf("上传数据不符 %x", got)
				}
			} else {
				_, err = data.Write(content)
			}
			_ = data.Close()
			if err != nil {
				return err
			}
			reply = "226 Done"
			if op == "RETR-426" {
				reply = "426 Incomplete"
			}
		case "QUIT":
			return nil
		default:
			return fmt.Errorf("未预期的命令 %s", verb)
		}
		if err := control.PrintfLine("%s", reply); err != nil {
			return err
		}
	}
}
