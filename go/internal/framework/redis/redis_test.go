package redis

import (
	"context"
	"strings"
	"testing"
)

// 合成的连接串：密码只用于检查错误里不会出现，不对应任何真实服务。
const syntheticSecret = "synthetic-Secret-7f3a"

func TestOpenErrorsDoNotLeakCredentials(t *testing.T) {
	for _, rawURL := range []string{
		"redis://:" + syntheticSecret + "@127.0.0.1:notaport/0",
		"redis://user:" + syntheticSecret + "@127.0.0.1:6379/abc",
		"http://:" + syntheticSecret + "@127.0.0.1:6379/0",
		"redis://:" + syntheticSecret + "@[::1/0",
		// 端口 1 拒绝连接：PING 失败的错误同样不能带密码
		"redis://:" + syntheticSecret + "@127.0.0.1:1/0",
	} {
		client, err := Open(context.Background(), rawURL)
		if err == nil {
			_ = client.Close()
			t.Fatalf("%s 应失败", strings.ReplaceAll(rawURL, syntheticSecret, "***"))
		}
		if strings.Contains(err.Error(), syntheticSecret) {
			t.Errorf("错误信息泄露了密码: %v", strings.ReplaceAll(err.Error(), syntheticSecret, "***"))
		}
	}
}
