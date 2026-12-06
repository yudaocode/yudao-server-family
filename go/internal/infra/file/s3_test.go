package file

import (
	"context"
	"net/url"
	"strings"
	"testing"

	"yudao-server-family/go/internal/infra/enums"
)

func TestResolveS3Region(t *testing.T) {
	cases := []struct {
		name, region, endpoint, want string
	}{
		{"配置的区域优先", "eu-west-1", "https://s3.us-west-2.amazonaws.com", "eu-west-1"},
		{"空 endpoint", "", "", "us-east-1"},
		{"MinIO", "", "http://127.0.0.1:9000", "us-east-1"},
		{"AWS 带区域", "", "https://s3.us-west-2.amazonaws.com", "us-west-2"},
		{"AWS 无协议头", "", "s3.ap-southeast-1.amazonaws.com", "ap-southeast-1"},
		{"AWS 双栈", "", "https://s3.dualstack.us-west-2.amazonaws.com", "dualstack.us-west-2"},
		{"AWS accelerate 区域段", "", "https://s3.accelerate.amazonaws.com", "us-east-1"},
		{"AWS 全局域名（同 Java 抛 StringIndexOutOfBounds）", "", "https://s3.amazonaws.com", "error"},
		{"AWS s3-accelerate", "", "https://s3-accelerate.amazonaws.com", "us-east-1"},
		{"AWS 其它前缀", "", "https://bucket.s3.us-west-2.amazonaws.com", "us-east-1"},
		{"阿里云", "", "https://oss-cn-beijing.aliyuncs.com", "cn-beijing"},
		{"阿里云无协议头", "", "oss-cn-hangzhou.aliyuncs.com", "cn-hangzhou"},
		{"阿里云内网", "", "oss-cn-beijing-internal.aliyuncs.com", "cn-beijing-internal"},
		{"阿里云空区域段（Java substring 得空串，取默认值）", "", "oss-.aliyuncs.com", "us-east-1"},
		{"阿里云只有 oss- 前缀、后面不是区域段", "", "oss-x.aliyuncs.com.cn", "x"},
		{"阿里云不以 oss- 开头", "", "https://bucket.oss-cn-beijing.aliyuncs.com", "us-east-1"},
		{"腾讯云", "", "https://cos.ap-shanghai.myqcloud.com", "ap-shanghai"},
		{"腾讯云全局域名（同 Java 抛异常）", "", "https://cos.myqcloud.com", "error"},
		{"七牛云", "", "https://s3.cn-east-1.qiniucs.com", "us-east-1"},
		{"RustFS", "", "http://localhost:9000", "us-east-1"},
		{"协议头大写", "", "HTTPS://oss-cn-shanghai.aliyuncs.com", "cn-shanghai"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got, err := resolveS3Region(c.region, c.endpoint)
			if err != nil {
				got = "error"
			}
			if got != c.want {
				t.Errorf("resolveS3Region(%q, %q) = %q（%v），期望 %q", c.region, c.endpoint, got, err, c.want)
			}
		})
	}
}

func TestPlanS3(t *testing.T) {
	cases := []struct {
		name                                 string
		endpoint, domain, bucket             string
		pathStyle                            bool
		wantDomain, wantEndpoint, wantSigner string
	}{
		{"MinIO 路径风格", "http://127.0.0.1:9000", "", "b", true,
			"http://127.0.0.1:9000/b", "http://127.0.0.1:9000", "http://127.0.0.1:9000"},
		{"MinIO 自定义域名带桶", "http://127.0.0.1:9000", "https://files.example.com/b", "b", true,
			"https://files.example.com/b", "http://127.0.0.1:9000", "https://files.example.com"},
		{"阿里云虚拟主机风格", "oss-cn-beijing.aliyuncs.com", "", "b", false,
			"https://b.oss-cn-beijing.aliyuncs.com", "https://oss-cn-beijing.aliyuncs.com", "https://oss-cn-beijing.aliyuncs.com"},
		{"阿里云自定义域名只用于访问", "https://oss-cn-beijing.aliyuncs.com", "https://cdn.example.com", "b", false,
			"https://cdn.example.com", "https://oss-cn-beijing.aliyuncs.com", "https://oss-cn-beijing.aliyuncs.com"},
		{"七牛云自定义域名", "s3.cn-east-1.qiniucs.com", "https://cdn.example.com", "b", true,
			"https://cdn.example.com", "https://s3.cn-east-1.qiniucs.com", "https://s3.cn-east-1.qiniucs.com"},
		{"腾讯云虚拟主机风格", "cos.ap-shanghai.myqcloud.com", "", "b-1250000000", false,
			"https://b-1250000000.cos.ap-shanghai.myqcloud.com", "https://cos.ap-shanghai.myqcloud.com", "https://cos.ap-shanghai.myqcloud.com"},
		{"路径风格但 domain 不以桶结尾", "http://127.0.0.1:9000", "https://files.example.com", "b", true,
			"https://files.example.com", "http://127.0.0.1:9000", "https://files.example.com"},
		{"虚拟主机风格但 domain 不含桶", "https://s3.us-west-2.amazonaws.com", "https://cdn.example.com", "b", false,
			"https://cdn.example.com", "https://s3.us-west-2.amazonaws.com", "https://cdn.example.com"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got, err := planS3(c.endpoint, c.domain, c.bucket, "", c.pathStyle)
			if err != nil {
				t.Fatal(err)
			}
			if got.domain != c.wantDomain || got.endpoint != c.wantEndpoint || got.presignerEndpoint != c.wantSigner {
				t.Errorf("planS3 = %+v，期望 domain=%q endpoint=%q presigner=%q", got, c.wantDomain, c.wantEndpoint, c.wantSigner)
			}
		})
	}
}

// s3TestClient 按配置构造 S3 客户端；构造与预签名都只在本地计算，不访问网络。
func s3TestClient(t *testing.T, endpoint, domain, bucket, region string, pathStyle, public bool) s3Client {
	t.Helper()
	config, err := parseClientConfig(enums.FileStorageS3, map[string]any{
		"endpoint": endpoint, "domain": domain, "bucket": bucket, "accessKey": "AKIDTEST", "accessSecret": "secret-test",
		"enablePathStyleAccess": pathStyle, "enablePublicAccess": public, "region": region,
	})
	if err != nil {
		t.Fatalf("解析配置: %v", err)
	}
	client, err := newS3Client(7, config)
	if err != nil {
		t.Fatalf("newS3Client: %v", err)
	}
	return client.(s3Client)
}

func mustParse(t *testing.T, raw string) *url.URL {
	t.Helper()
	parsed, err := url.Parse(raw)
	if err != nil {
		t.Fatalf("解析 %q: %v", raw, err)
	}
	return parsed
}

func TestS3PublicURL(t *testing.T) {
	c := s3TestClient(t, "http://127.0.0.1:9000", "", "pub", "", true, true)
	if c.domain != "http://127.0.0.1:9000/pub" || c.presignDomain != "http://127.0.0.1:9000/pub" {
		t.Fatalf("domain=%q presignDomain=%q", c.domain, c.presignDomain)
	}
	got, err := c.presignGet(context.Background(), "20261206/中文 a+b%.png", nil)
	if err != nil {
		t.Fatal(err)
	}
	want := "http://127.0.0.1:9000/pub/20261206/%E4%B8%AD%E6%96%87%20a+b%25.png"
	if got != want {
		t.Errorf("公开地址 = %q，期望 %q", got, want)
	}
	// 完整地址（domain 开头）解码还原对象名后重新拼接，往返不变
	back, err := c.presignGet(context.Background(), got+"?x=1#frag", nil)
	if err != nil || back != want {
		t.Errorf("往返 = %q, %v，期望 %q", back, err, want)
	}
}

func TestS3PublicNullFlagIsPublic(t *testing.T) {
	// 兼容老版本：enablePublicAccess 为 null 时按公开访问（Java `!BooleanUtil.isFalse`）
	config, err := parseClientConfig(enums.FileStorageS3, map[string]any{
		"endpoint": "http://127.0.0.1:9000", "bucket": "bbb", "accessKey": "a", "accessSecret": "s", "enablePathStyleAccess": true,
	})
	if err == nil {
		t.Fatalf("enablePublicAccess 为 null 应被校验拒绝：%v", config)
	}
	config.class = classOfStorage(enums.FileStorageS3)
	config.values = map[string]any{"endpoint": "http://127.0.0.1:9000", "bucket": "bbb", "accessKey": "a", "accessSecret": "s",
		"enablePathStyleAccess": true}
	client, err := newS3Client(1, config)
	if err != nil {
		t.Fatal(err)
	}
	if !client.(s3Client).public {
		t.Error("库里 enablePublicAccess 为 null 的老配置应按公开访问")
	}
}

func TestS3PrivatePresign(t *testing.T) {
	c := s3TestClient(t, "http://127.0.0.1:9000", "", "priv", "", true, false)
	signed, err := c.presignGet(context.Background(), "20261206/a.png", nil)
	if err != nil {
		t.Fatal(err)
	}
	u := mustParse(t, signed)
	if u.Scheme != "http" || u.Host != "127.0.0.1:9000" || u.Path != "/priv/20261206/a.png" {
		t.Errorf("预签名地址 = %q", signed)
	}
	query := u.Query()
	if query.Get("X-Amz-Expires") != "86400" || query.Get("X-Amz-Signature") == "" || query.Get("X-Amz-Algorithm") != "AWS4-HMAC-SHA256" {
		t.Errorf("签名参数 = %v", query)
	}
	if !strings.HasPrefix(query.Get("X-Amz-Credential"), "AKIDTEST/") || !strings.HasSuffix(query.Get("X-Amz-Credential"), "/us-east-1/s3/aws4_request") {
		t.Errorf("X-Amz-Credential = %q", query.Get("X-Amz-Credential"))
	}
	if query.Has("response-content-disposition") {
		t.Errorf("png 不应带 response-content-disposition：%v", query)
	}

	// 可携带脚本的类型要求按附件下载，其它类型没有
	for _, tc := range []struct {
		path       string
		attachment bool
	}{{"20261206/a.svg", true}, {"20261206/a.HTML", true}, {"20261206/a.xml", true}, {"20261206/a.pdf", false}, {"20261206/noext", false}} {
		signed, err := c.presignGet(context.Background(), tc.path, nil)
		if err != nil {
			t.Fatal(err)
		}
		got := mustParse(t, signed).Query().Get("response-content-disposition")
		if tc.attachment && got != "attachment" || !tc.attachment && got != "" {
			t.Errorf("%s 的 response-content-disposition = %q", tc.path, got)
		}
	}

	// 指定有效期
	seconds := int64(3600)
	signed, err = c.presignGet(context.Background(), "20261206/a.png", &seconds)
	if err != nil || mustParse(t, signed).Query().Get("X-Amz-Expires") != "3600" {
		t.Errorf("有效期 3600：%q, %v", signed, err)
	}
	// 超过 7 天或不足 1 秒不能签名
	for _, bad := range []int64{0, 7*24*3600 + 1} {
		if _, err := c.presignGet(context.Background(), "a.png", &bad); err == nil {
			t.Errorf("有效期 %d 秒应报错", bad)
		}
	}

	// 已签发的预签名地址（presignDomain 开头）还原对象名后重新签名
	again, err := c.presignGet(context.Background(), signed, nil)
	if err != nil {
		t.Fatal(err)
	}
	if mustParse(t, again).Path != "/priv/20261206/a.png" {
		t.Errorf("重新签名的路径 = %q", again)
	}

	// 裸对象名约定是未编码的，不按 URL 解码
	signed, err = c.presignGet(context.Background(), "20261206/a%20b+c.png", nil)
	if err != nil || mustParse(t, signed).EscapedPath() != "/priv/20261206/a%2520b%2Bc.png" {
		t.Errorf("裸对象名 = %q, %v", signed, err)
	}
}

func TestS3PresignPut(t *testing.T) {
	c := s3TestClient(t, "http://127.0.0.1:9000", "", "priv", "us-west-2", true, false)
	signed, err := c.presignPut(context.Background(), "d/20261206/a b.png")
	if err != nil {
		t.Fatal(err)
	}
	u := mustParse(t, signed)
	if u.Path != "/priv/d/20261206/a b.png" || u.Query().Get("X-Amz-Expires") != "86400" ||
		!strings.Contains(u.Query().Get("X-Amz-Credential"), "/us-west-2/s3/") {
		t.Errorf("PUT 预签名 = %q", signed)
	}
}

func TestS3VirtualHostAndCustomDomain(t *testing.T) {
	// 阿里云：虚拟主机风格，自定义域名只用于访问，签名用服务商的 endpoint
	c := s3TestClient(t, "https://oss-cn-beijing.aliyuncs.com", "https://cdn.example.com", "bkt", "", false, false)
	if c.presignDomain != "https://bkt.oss-cn-beijing.aliyuncs.com" {
		t.Fatalf("presignDomain = %q", c.presignDomain)
	}
	signed, err := c.presignGet(context.Background(), "https://cdn.example.com/20261206/%E4%B8%AD.png?old=1", nil)
	if err != nil {
		t.Fatal(err)
	}
	u := mustParse(t, signed)
	if u.Host != "bkt.oss-cn-beijing.aliyuncs.com" || u.Path != "/20261206/中.png" ||
		!strings.Contains(u.Query().Get("X-Amz-Credential"), "/cn-beijing/s3/") {
		t.Errorf("自定义域名地址的预签名 = %q", signed)
	}
	// 入库的预签名地址（presignDomain 开头）同样还原对象名
	again, err := c.presignGet(context.Background(), signed, nil)
	if err != nil || mustParse(t, again).Path != "/20261206/中.png" {
		t.Errorf("预签名地址再签名 = %q, %v", again, err)
	}
	// 公开访问时返回自定义域名
	pub := s3TestClient(t, "https://oss-cn-beijing.aliyuncs.com", "https://cdn.example.com", "bkt", "", false, true)
	got, err := pub.presignGet(context.Background(), "20261206/中.png", nil)
	if err != nil || got != "https://cdn.example.com/20261206/%E4%B8%AD.png" {
		t.Errorf("公开访问 = %q, %v", got, err)
	}
}

func TestS3EndpointRejected(t *testing.T) {
	for _, endpoint := range []string{"http://127.0.0.1:9000/prefix", "ftp://host", "", "http://"} {
		config, err := parseClientConfig(enums.FileStorageS3, map[string]any{
			"endpoint": endpoint, "bucket": "bbb", "accessKey": "a", "accessSecret": "s",
			"enablePathStyleAccess": true, "enablePublicAccess": true,
		})
		if err != nil {
			t.Fatalf("%q: %v", endpoint, err)
		}
		if _, err := newS3Client(1, config); err == nil {
			t.Errorf("endpoint %q 应报错", endpoint)
		}
	}
}

func TestRemoveURLPathQueryAndFragment(t *testing.T) {
	cases := map[string]string{
		"a/b.png":         "a/b.png",
		"a/b.png?x=1":     "a/b.png",
		"a/b.png#f":       "a/b.png",
		"a/b.png?x=1#f":   "a/b.png",
		"a/b.png#f?x=1":   "a/b.png",
		"?x":              "",
		"":                "",
		"a/b%3Fc.png?x=1": "a/b%3Fc.png",
	}
	for in, want := range cases {
		if got := removeURLPathQueryAndFragment(in); got != want {
			t.Errorf("removeURLPathQueryAndFragment(%q) = %q，期望 %q", in, got, want)
		}
	}
}
