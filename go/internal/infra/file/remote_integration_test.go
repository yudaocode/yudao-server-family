package file

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/minio/minio-go/v7"
	"github.com/minio/minio-go/v7/pkg/credentials"

	"yudao-server-family/go/internal/infra/enums"
)

// 真服务的集成测试：连接调用方事先启动的本轮专用 MinIO、SFTP、FTP 容器（只绑 127.0.0.1），变量与 HTTP E2E
// （e2e/go/test_infra_file_storage.py）相同。没有设置对应变量时跳过，默认 `go test` 不跑、不报告通过。
//
//	E2E_FILE_S3_ENDPOINT、E2E_FILE_S3_ACCESS_KEY、E2E_FILE_S3_SECRET_KEY、可选 E2E_FILE_S3_VHOST_ENDPOINT
//	E2E_FILE_SFTP_HOST、_PORT、_USER、_PASSWORD、_BASE_PATH
//	E2E_FILE_FTP_HOST、_PORT、_USER、_PASSWORD、_BASE_PATH、_MODE

func requireEnv(t *testing.T, names ...string) map[string]string {
	t.Helper()
	values := map[string]string{}
	for _, name := range names {
		value := os.Getenv(name)
		if value == "" {
			t.Skipf("未设置 %s，跳过真服务集成测试", name)
		}
		values[name] = value
	}
	return values
}

func httpDo(t *testing.T, method, target string, body []byte, header http.Header) (int, http.Header, []byte) {
	t.Helper()
	request, err := http.NewRequest(method, target, bytes.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	for key, values := range header {
		request.Header[key] = values
	}
	client := &http.Client{Timeout: 20 * time.Second, Transport: &http.Transport{Proxy: nil}}
	response, err := client.Do(request)
	if err != nil {
		t.Fatalf("%s %s: %v", method, target, err)
	}
	defer response.Body.Close()
	data, err := io.ReadAll(response.Body)
	if err != nil {
		t.Fatal(err)
	}
	return response.StatusCode, response.Header, data
}

func integrationConfig(t *testing.T, storage int, raw map[string]any) fileClient {
	t.Helper()
	config, err := parseClientConfig(storage, raw)
	if err != nil {
		t.Fatal(err)
	}
	client, err := newFileClient(nil, 31, config)
	if err != nil {
		t.Fatal(err)
	}
	return client
}

// readerOf 返回读完并关闭 client.open 结果的函数，打开失败或对象不存在时让测试失败。
func readerOf(t *testing.T) func(io.ReadCloser, error) []byte {
	return func(reader io.ReadCloser, err error) []byte {
		t.Helper()
		if err != nil || reader == nil {
			t.Fatalf("打开失败：%v（reader=%v）", err, reader)
		}
		defer reader.Close()
		data, err := io.ReadAll(reader)
		if err != nil {
			t.Fatal(err)
		}
		return data
	}
}

func TestRemoteS3(t *testing.T) {
	env := requireEnv(t, "E2E_FILE_S3_ENDPOINT", "E2E_FILE_S3_ACCESS_KEY", "E2E_FILE_S3_SECRET_KEY")
	endpoint := env["E2E_FILE_S3_ENDPOINT"]
	admin, err := minio.New(strings.TrimPrefix(endpoint, "http://"), &minio.Options{
		Creds:  credentials.NewStaticV4(env["E2E_FILE_S3_ACCESS_KEY"], env["E2E_FILE_S3_SECRET_KEY"], ""),
		Region: "us-east-1",
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	suffix := strconv.FormatInt(time.Now().UnixNano(), 36)
	publicBucket, privateBucket := "it-pub-"+suffix, "it-priv-"+suffix
	for _, bucket := range []string{publicBucket, privateBucket} {
		if err := admin.MakeBucket(ctx, bucket, minio.MakeBucketOptions{Region: "us-east-1"}); err != nil {
			t.Fatalf("建桶 %s: %v", bucket, err)
		}
	}
	policy := `{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"AWS":["*"]},"Action":["s3:GetObject"],"Resource":["arn:aws:s3:::` + publicBucket + `/*"]}]}`
	if err := admin.SetBucketPolicy(ctx, publicBucket, policy); err != nil {
		t.Fatal(err)
	}

	build := func(endpoint, bucket string, pathStyle, public bool) fileClient {
		return integrationConfig(t, enums.FileStorageS3, map[string]any{
			"endpoint": endpoint, "bucket": bucket, "accessKey": env["E2E_FILE_S3_ACCESS_KEY"],
			"accessSecret": env["E2E_FILE_S3_SECRET_KEY"], "enablePathStyleAccess": pathStyle, "enablePublicAccess": public,
		})
	}
	png := append([]byte{0x89, 'P', 'N', 'G', 0x0d, 0x0a, 0x1a, 0x0a}, bytes.Repeat([]byte("png-data"), 5000)...)
	svg := []byte(`<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>`)

	t.Run("公开桶路径风格", func(t *testing.T) {
		client := build(endpoint, publicBucket, true, true)
		path := "d/20261206/中文 a+b%.png"
		got, err := client.upload(ctx, bytes.NewReader(png), path, "image/png", nil)
		if err != nil {
			t.Fatalf("上传: %v", err)
		}
		want := endpoint + "/" + publicBucket + "/d/20261206/%E4%B8%AD%E6%96%87%20a+b%25.png"
		if got != want {
			t.Fatalf("URL = %q，期望 %q", got, want)
		}
		status, _, data := httpDo(t, "GET", got, nil, nil)
		if status != 200 || !bytes.Equal(data, png) {
			t.Fatalf("匿名读取公开桶：%d，内容一致=%v", status, bytes.Equal(data, png))
		}
		if data := readerOf(t)(client.open(ctx, path)); !bytes.Equal(data, png) {
			t.Error("open 的内容与上传不一致")
		}
		// SVG：上传时带 Content-Disposition: attachment；普通类型没有
		svgURL, err := client.upload(ctx, bytes.NewReader(svg), "d/a.svg", "image/svg+xml", nil)
		if err != nil {
			t.Fatal(err)
		}
		_, header, _ := httpDo(t, "GET", svgURL, nil, nil)
		if header.Get("Content-Disposition") != "attachment" {
			t.Errorf("svg 的 Content-Disposition = %q", header.Get("Content-Disposition"))
		}
		_, header, _ = httpDo(t, "GET", got, nil, nil)
		if header.Get("Content-Disposition") != "" || header.Get("Content-Type") != "image/png" {
			t.Errorf("png 的 Content-Disposition=%q Content-Type=%q", header.Get("Content-Disposition"), header.Get("Content-Type"))
		}
		// 删除后消失；不存在的对象 open 报错（Java 的 NoSuchKeyException），再删除同样成功
		if err := client.delete(ctx, path); err != nil {
			t.Fatal(err)
		}
		if status, _, _ := httpDo(t, "GET", got, nil, nil); status != 404 {
			t.Errorf("删除后直链状态 = %d", status)
		}
		if reader, err := client.open(ctx, path); err == nil {
			_ = reader.Close()
			t.Error("不存在的对象 open 应报错")
		}
		if err := client.delete(ctx, path); err != nil {
			t.Errorf("S3 删除不存在的对象应成功：%v", err)
		}
	})

	t.Run("私有桶预签名", func(t *testing.T) {
		client := build(endpoint, privateBucket, true, false)
		path := "d/20261206/p.png"
		got, err := client.upload(ctx, bytes.NewReader(png), path, "image/png", nil)
		if err != nil {
			t.Fatalf("上传: %v", err)
		}
		if !strings.Contains(got, "X-Amz-Signature=") {
			t.Fatalf("私有桶返回的应是预签名地址：%q", got)
		}
		if status, _, data := httpDo(t, "GET", got, nil, nil); status != 200 || !bytes.Equal(data, png) {
			t.Errorf("预签名地址读取：%d", status)
		}
		unsigned := endpoint + "/" + privateBucket + "/" + path
		if status, _, _ := httpDo(t, "GET", unsigned, nil, nil); status != 403 {
			t.Errorf("私有桶直链匿名读取应 403，实际 %d", status)
		}
		// 入库的预签名地址（presignDomain 开头）重新签名后仍可读
		again, err := client.presignGet(ctx, got, nil)
		if err != nil {
			t.Fatal(err)
		}
		if status, _, _ := httpDo(t, "GET", again, nil, nil); status != 200 {
			t.Errorf("重新签名的地址读取：%d", status)
		}
		// 可携带脚本的类型：预签名读取带 response-content-disposition=attachment
		if _, err := client.upload(ctx, bytes.NewReader(svg), "d/p.svg", "image/svg+xml", nil); err != nil {
			t.Fatal(err)
		}
		signed, err := client.presignGet(ctx, "d/p.svg", nil)
		if err != nil {
			t.Fatal(err)
		}
		status, header, _ := httpDo(t, "GET", signed, nil, nil)
		if status != 200 || header.Get("Content-Disposition") != "attachment" {
			t.Errorf("svg 预签名读取：%d Content-Disposition=%q", status, header.Get("Content-Disposition"))
		}
		// 预签名直传
		putURL, err := client.presignPut(ctx, "d/20261206/direct.png")
		if err != nil {
			t.Fatal(err)
		}
		if status, _, body := httpDo(t, "PUT", putURL, png, nil); status != 200 {
			t.Fatalf("预签名 PUT：%d %s", status, body)
		}
		if data := readerOf(t)(client.open(ctx, "d/20261206/direct.png")); !bytes.Equal(data, png) {
			t.Error("直传内容不一致")
		}
		// 错误的密钥
		bad := integrationConfig(t, enums.FileStorageS3, map[string]any{
			"endpoint": endpoint, "bucket": privateBucket, "accessKey": env["E2E_FILE_S3_ACCESS_KEY"],
			"accessSecret": "wrong-secret-value", "enablePathStyleAccess": true, "enablePublicAccess": false,
		})
		if _, err := bad.upload(ctx, bytes.NewReader(png), "d/x.png", "image/png", nil); err == nil {
			t.Error("密钥错误应上传失败")
		} else if strings.Contains(err.Error(), "wrong-secret-value") {
			t.Errorf("错误信息不应带密钥：%v", err)
		}
	})

	t.Run("虚拟主机风格", func(t *testing.T) {
		vhost := os.Getenv("E2E_FILE_S3_VHOST_ENDPOINT")
		if vhost == "" {
			t.Skip("未设置 E2E_FILE_S3_VHOST_ENDPOINT")
		}
		// MinIO 以 MINIO_DOMAIN=localhost 启动，bucket.localhost:端口 指向同一服务；domain 带桶名的主机，presigner 去掉桶名
		parsed, _ := url.Parse(vhost)
		domain := "http://" + publicBucket + "." + parsed.Host
		client := integrationConfig(t, enums.FileStorageS3, map[string]any{
			"endpoint": vhost, "domain": domain, "bucket": publicBucket, "accessKey": env["E2E_FILE_S3_ACCESS_KEY"],
			"accessSecret": env["E2E_FILE_S3_SECRET_KEY"], "enablePathStyleAccess": false, "enablePublicAccess": true,
		})
		got, err := client.upload(ctx, bytes.NewReader(png), "v/a.png", "image/png", nil)
		if err != nil {
			t.Fatalf("虚拟主机风格上传: %v", err)
		}
		if want := domain + "/v/a.png"; got != want {
			t.Errorf("公开地址 = %q，期望 %q", got, want)
		}
		if data := readerOf(t)(client.open(ctx, "v/a.png")); !bytes.Equal(data, png) {
			t.Error("虚拟主机风格读取不一致")
		}
		// 经路径风格的公开桶直链确认对象确实写进了这个桶
		if status, _, data := httpDo(t, "GET", endpoint+"/"+publicBucket+"/v/a.png", nil, nil); status != 200 || !bytes.Equal(data, png) {
			t.Errorf("路径风格直链读取：%d", status)
		}
		// 私有访问的预签名地址用服务商的 endpoint（bucket.主机）
		private := integrationConfig(t, enums.FileStorageS3, map[string]any{
			"endpoint": vhost, "domain": "http://" + privateBucket + "." + parsed.Host, "bucket": privateBucket,
			"accessKey": env["E2E_FILE_S3_ACCESS_KEY"], "accessSecret": env["E2E_FILE_S3_SECRET_KEY"],
			"enablePathStyleAccess": false, "enablePublicAccess": false,
		})
		signed, err := private.upload(ctx, bytes.NewReader(png), "v/p.png", "image/png", nil)
		if err != nil {
			t.Fatal(err)
		}
		if status, _, data := httpDo(t, "GET", signed, nil, nil); status != 200 || !bytes.Equal(data, png) {
			t.Errorf("虚拟主机风格的预签名读取：%d", status)
		}
	})
}

func TestRemoteSFTP(t *testing.T) {
	env := requireEnv(t, "E2E_FILE_SFTP_HOST", "E2E_FILE_SFTP_PORT", "E2E_FILE_SFTP_USER", "E2E_FILE_SFTP_PASSWORD", "E2E_FILE_SFTP_BASE_PATH")
	build := func(password string) fileClient {
		return integrationConfig(t, enums.FileStorageSFTP, map[string]any{
			"basePath": env["E2E_FILE_SFTP_BASE_PATH"] + "/it-" + strconv.FormatInt(time.Now().UnixNano(), 36),
			"domain":   "http://files.example.com", "host": env["E2E_FILE_SFTP_HOST"], "port": json.Number(env["E2E_FILE_SFTP_PORT"]),
			"username": env["E2E_FILE_SFTP_USER"], "password": password,
		})
	}
	ctx := context.Background()
	client := build(env["E2E_FILE_SFTP_PASSWORD"])
	content := bytes.Repeat([]byte("sftp-真服务-"), 50000)
	if _, err := client.upload(ctx, bytes.NewReader(content), "d/20261206/中文 a.png", "image/png", nil); err != nil {
		t.Fatalf("上传: %v", err)
	}
	if data := readerOf(t)(client.open(ctx, "d/20261206/中文 a.png")); !bytes.Equal(data, content) {
		t.Fatal("内容不一致")
	}
	if reader, err := client.open(ctx, "d/20261206/none.png"); err == nil {
		_ = reader.Close()
		t.Error("不存在的文件 open 应报错")
	}
	if err := client.delete(ctx, "d/20261206/中文 a.png"); err != nil {
		t.Fatal(err)
	}
	if reader, err := client.open(ctx, "d/20261206/中文 a.png"); err == nil {
		_ = reader.Close()
		t.Error("删除后 open 应报错")
	}
	if err := client.delete(ctx, "d/20261206/中文 a.png"); err == nil {
		t.Error("删除不存在的文件应报错（Java 的 rm 抛异常）")
	}
	if _, err := build("wrong-password").upload(ctx, bytes.NewReader(content), "d/x.png", "image/png", nil); err == nil {
		t.Error("密码错误应失败")
	}
}

func TestRemoteFTP(t *testing.T) {
	env := requireEnv(t, "E2E_FILE_FTP_HOST", "E2E_FILE_FTP_PORT", "E2E_FILE_FTP_USER", "E2E_FILE_FTP_PASSWORD", "E2E_FILE_FTP_BASE_PATH")
	for _, base := range []string{env["E2E_FILE_FTP_BASE_PATH"], os.Getenv("E2E_FILE_FTP_RELATIVE_BASE_PATH")} {
		if base != "" {
			t.Run(base, func(t *testing.T) { runRemoteFTP(t, env, base) })
		}
	}
}

func runRemoteFTP(t *testing.T, env map[string]string, basePath string) {
	build := func(password string) fileClient {
		return integrationConfig(t, enums.FileStorageFTP, map[string]any{
			"basePath": basePath + "/it-" + strconv.FormatInt(time.Now().UnixNano(), 36),
			"domain":   "http://files.example.com", "host": env["E2E_FILE_FTP_HOST"], "port": json.Number(env["E2E_FILE_FTP_PORT"]),
			"username": env["E2E_FILE_FTP_USER"], "password": password, "mode": "Passive",
		})
	}
	ctx := context.Background()
	client := build(env["E2E_FILE_FTP_PASSWORD"])
	content := bytes.Repeat([]byte("ftp-真服务-"), 50000)
	if _, err := client.upload(ctx, bytes.NewReader(content), "d/20261206/中文 a.png", "image/png", nil); err != nil {
		t.Fatalf("上传: %v", err)
	}
	if data := readerOf(t)(client.open(ctx, "d/20261206/中文 a.png")); !bytes.Equal(data, content) {
		t.Fatal("内容不一致")
	}
	// 覆盖
	if _, err := client.upload(ctx, bytes.NewReader([]byte("short")), "d/20261206/中文 a.png", "image/png", nil); err != nil {
		t.Fatal(err)
	}
	if data := readerOf(t)(client.open(ctx, "d/20261206/中文 a.png")); string(data) != "short" {
		t.Fatalf("覆盖后内容 = %d 字节", len(data))
	}
	// 文件、目录不存在：550 返回 nil
	if reader, err := client.open(ctx, "d/20261206/none.png"); err != nil || reader != nil {
		t.Errorf("文件不存在应返回 nil, nil：%v %v", reader, err)
	}
	if reader, err := client.open(ctx, "no-dir/none.png"); err != nil || reader != nil {
		t.Errorf("目录不存在应返回 nil, nil：%v %v", reader, err)
	}
	if err := client.delete(ctx, "d/20261206/中文 a.png"); err != nil {
		t.Fatal(err)
	}
	if reader, err := client.open(ctx, "d/20261206/中文 a.png"); err != nil || reader != nil {
		t.Errorf("删除后应返回 nil, nil：%v %v", reader, err)
	}
	// hutool 的 deleteFile 对不存在的文件返回 false、不抛异常；目录不存在时 cd 失败抛异常
	if err := client.delete(ctx, "d/20261206/中文 a.png"); err != nil {
		t.Errorf("删除不存在的文件应成功：%v", err)
	}
	if err := client.delete(ctx, "no-dir/none.png"); err == nil {
		t.Error("目录不存在时删除应报错")
	}
	if _, err := build("wrong-password").upload(ctx, bytes.NewReader(content), "d/x.png", "image/png", nil); err == nil {
		t.Error("密码错误应失败")
	}
}
