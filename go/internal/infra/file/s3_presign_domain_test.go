package file

import (
	"context"
	"strings"
	"testing"
)

// TestS3DomainWithPathKeepsClient domain 带路径时签名 endpoint 也带路径（minio-go 不支持）：客户端照常建成，公开地址
// 照常拼接，只有签名操作报错（e2e RegistrationFailureKeepsObjectTest.test_s3：超长域名的配置先写入对象再登记失败，
// 对象留在原位，Java S3FileClient#doInit 不因此失败）。
func TestS3DomainWithPathKeepsClient(t *testing.T) {
	domain := "http://a.example/" + strings.Repeat("d", 1100)
	pub := s3TestClient(t, "http://127.0.0.1:9000", domain, "bkt", "", true, true)
	if pub.presignErr == nil || pub.presigner != nil || pub.presignDomain != "" {
		t.Fatalf("presignErr=%v presignDomain=%q", pub.presignErr, pub.presignDomain)
	}
	got, err := pub.presignGet(context.Background(), "d/kept.png", nil)
	if err != nil || got != domain+"/d/kept.png" {
		t.Fatalf("公开地址 = %q, %v", got, err)
	}
	// 以 "/" 开头的裸对象名不能被空的 presignDomain 误当成预签名地址
	if name, err := pub.objectName("/x.png"); err != nil || name != "/x.png" {
		t.Errorf("objectName = %q, %v", name, err)
	}

	priv := s3TestClient(t, "http://127.0.0.1:9000", domain, "bkt", "", true, false)
	if _, err := priv.presignGet(context.Background(), "d/kept.png", nil); err == nil {
		t.Error("私有读地址需要签名，应报错")
	}
	if _, err := priv.presignPut(context.Background(), "d/kept.png"); err == nil {
		t.Error("PUT 预签名应报错")
	}
}
