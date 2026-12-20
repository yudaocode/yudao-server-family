package file

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/minio/minio-go/v7"
	"github.com/minio/minio-go/v7/pkg/credentials"

	"yudao-server-family/go/internal/infra/file/filetype"
)

const (
	// s3PresignExpiry S3FileClient#EXPIRATION_DEFAULT：预签名地址的默认有效期。
	s3PresignExpiry = 24 * time.Hour
	// s3PresignDomainKey 计算 presignDomain 时本地签名用的对象名（不访问存储）。
	s3PresignDomainKey = "presign-domain"
	// s3DefaultRegion 配置与 endpoint 都推不出区域时的默认值。
	s3DefaultRegion = "us-east-1"

	s3EndpointQiniu   = "qiniucs.com"
	s3EndpointAliyun  = "aliyuncs.com"
	s3EndpointTencent = "myqcloud.com"
)

// s3Client S3FileClient：基于 S3 协议的文件客户端，MinIO、RustFS、阿里云、腾讯云、七牛云、华为云等。
//
// 客户端库是 minio-go（go/AGENTS.md 第 12 节）。Java 每个配置各留一个 S3Client 与 S3Presigner，这里每次取客户端时按
// 配置新建（构造不访问网络，指定了区域就不查询桶所在区域），所以没有跨请求共享的连接状态，并发安全。presigner 与 client
// 是两个 minio.Client：presigner 的地址与 client 不同（阿里云、七牛云的自定义域名只用于访问，签名要用服务商的 endpoint）。
type s3Client struct {
	noPresign
	configID int64
	bucket   string
	// domain 补全后的访问域名（config.domain，空时按 endpoint 与 bucket 推出，S3FileClient#buildDomain）。
	domain string
	// presignDomain 预签名地址的域名：对任意对象名本地签名一次，去掉对象名与签名参数后剩下的部分。入库的预签名地址
	// 靠它识别并还原对象名。
	presignDomain string
	// public 公开访问：enablePublicAccess 不是 false（null 也算公开，兼容老版本）。
	public    bool
	client    *minio.Client
	presigner *minio.Client
	// presignErr 签名地址建不出 presigner 的原因：domain 带路径前缀（如超长的自定义域名）时，按路径风格推出的签名
	// endpoint 也带路径，minio-go 不支持。Java 的 S3Presigner 接受带路径的 endpointOverride，doInit 不失败，所以这里
	// 只让需要签名的操作（私有读地址、PUT 预签名）报错，上传、读取、删除与公开地址照常。
	presignErr error
}

// s3Addresses 由配置推出的地址（S3FileClient#doInit）。
type s3Addresses struct {
	domain            string
	endpoint          string
	presignerEndpoint string
	region            string
}

// newS3Client S3FileClient#doInit。endpoint 不是 http、https 地址、带路径（minio-go 的 endpoint 只有主机与端口）或
// 签名参数不合法时报错，读写文件的接口按系统异常返回。
func newS3Client(configID int64, config ClientConfig) (fileClient, error) {
	pathStyle, _ := config.boolean("enablePathStyleAccess")
	public, set := config.boolean("enablePublicAccess")
	addr, err := planS3(config.str("endpoint"), config.str("domain"), config.str("bucket"), config.str("region"), pathStyle)
	if err != nil {
		return nil, err
	}
	creds := credentials.NewStaticV4(config.str("accessKey"), config.str("accessSecret"), "")
	client, err := newMinio(addr.endpoint, creds, addr.region, pathStyle)
	if err != nil {
		return nil, err
	}
	c := s3Client{configID: configID, bucket: config.str("bucket"), domain: addr.domain,
		public: !set || public, client: client}
	presigner, err := newMinio(addr.presignerEndpoint, creds, addr.region, pathStyle)
	if err != nil {
		// endpoint 本身合法（上面的 client 已建成），只是签名地址不受支持：延后到签名时报错，见 presignErr
		c.presignErr = fmt.Errorf("S3 预签名地址不受支持: %w", err)
		return c, nil
	}
	signed, err := presigner.PresignedGetObject(context.Background(), c.bucket, s3PresignDomainKey, s3PresignExpiry, nil)
	if err != nil {
		return nil, err
	}
	c.presigner = presigner
	c.presignDomain = strings.TrimSuffix(removeURLPathQueryAndFragment(signed.String()), "/"+s3PresignDomainKey)
	return c, nil
}

// planS3 由配置推出访问域名、两个 endpoint 与区域。
func planS3(endpoint, domain, bucket, region string, pathStyle bool) (s3Addresses, error) {
	region, err := resolveS3Region(region, endpoint)
	if err != nil {
		return s3Addresses{}, err
	}
	if domain == "" {
		domain = buildS3Domain(endpoint, bucket)
	}
	return s3Addresses{
		domain:            domain,
		endpoint:          buildS3Endpoint(endpoint),
		presignerEndpoint: buildS3PresignerEndpoint(endpoint, domain, bucket, pathStyle),
		region:            region,
	}, nil
}

// newMinio 按 endpoint 地址（http 或 https，不带路径）建 minio 客户端。enablePathStyleAccess 为 true 时路径风格
// （endpoint/bucket/key），否则虚拟主机风格（bucket.endpoint/key），与 Java 的 S3Configuration 相同。
func newMinio(endpoint string, creds *credentials.Credentials, region string, pathStyle bool) (*minio.Client, error) {
	parsed, err := url.Parse(endpoint)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Host == "" {
		return nil, errors.New("S3 endpoint 必须是 http 或 https 地址")
	}
	if (parsed.Path != "" && parsed.Path != "/") || parsed.RawQuery != "" || parsed.Fragment != "" || parsed.User != nil {
		return nil, errors.New("S3 endpoint 不支持带路径、查询串或用户信息")
	}
	lookup := minio.BucketLookupDNS
	if pathStyle {
		lookup = minio.BucketLookupPath
	}
	return minio.New(parsed.Host, &minio.Options{
		Creds: creds, Secure: parsed.Scheme == "https", Region: region, BucketLookup: lookup,
		// minio-go 默认重试 10 次，对不可达的 endpoint 会等很久；没有对照 AWS SDK for Java v2 的重试策略（go/AGENTS.md 第 13 节）
		MaxRetries: 3,
	})
}

// isHTTPURL hutool HttpUtil.isHttp、isHttps：不区分大小写的 `http://`、`https://` 前缀。
func isHTTPURL(text string) bool {
	return hasPrefixFold(text, "http://") || hasPrefixFold(text, "https://")
}

func hasPrefixFold(text, prefix string) bool {
	return len(text) >= len(prefix) && strings.EqualFold(text[:len(prefix)], prefix)
}

// buildS3Domain S3FileClient#buildDomain：endpoint 已带协议（MinIO、RustFS）时为 `endpoint/bucket`，否则为
// `https://bucket.endpoint`（阿里云、腾讯云、华为云）。
func buildS3Domain(endpoint, bucket string) string {
	if isHTTPURL(endpoint) {
		return endpoint + "/" + bucket
	}
	return "https://" + bucket + "." + endpoint
}

// buildS3Endpoint S3FileClient#buildEndpoint：补全协议头。
func buildS3Endpoint(endpoint string) string {
	if isHTTPURL(endpoint) {
		return endpoint
	}
	return "https://" + endpoint
}

// buildS3PresignerEndpoint S3FileClient#buildPresignerEndpoint：阿里云 OSS、七牛云的自定义域名只用于访问，签名用服务商
// 的 endpoint；其它按 domain 去掉桶：路径风格去掉结尾的 `/bucket`，虚拟主机风格把 `://bucket.` 换成 `://`。
// domain 是补全之后的值。
func buildS3PresignerEndpoint(endpoint, domain, bucket string, pathStyle bool) string {
	if strings.Contains(endpoint, s3EndpointAliyun) || strings.Contains(endpoint, s3EndpointQiniu) {
		return buildS3Endpoint(endpoint)
	}
	if pathStyle {
		return strings.TrimSuffix(domain, "/"+bucket)
	}
	return strings.ReplaceAll(domain, "://"+bucket+".", "://")
}

// resolveS3Region S3FileClient#resolveRegion：优先级为配置的区域、从 endpoint 解析的区域、默认 us-east-1。
// host 为 `s3.amazonaws.com`、`cos.myqcloud.com` 时 Java 的 `substring(开头, indexOf(...))` 起点大于终点，抛
// StringIndexOutOfBoundsException、客户端建不出来，这里同样返回错误（读写文件的接口按系统异常）；`oss-.aliyuncs.com`
// 起点等于终点，得到空串后取默认值。
func resolveS3Region(region, endpoint string) (string, error) {
	if region != "" {
		return region, nil
	}
	if endpoint == "" {
		return s3DefaultRegion, nil
	}
	host := endpoint
	if isHTTPURL(endpoint) {
		parsed, err := url.Parse(endpoint)
		if err != nil {
			return s3DefaultRegion, nil
		}
		host = parsed.Hostname()
	}
	if host == "" {
		return s3DefaultRegion, nil
	}
	// AWS：s3.{region}.amazonaws.com，s3-accelerate 等其它前缀用默认值
	if strings.Contains(host, "amazonaws.com") {
		if strings.HasPrefix(host, "s3.") {
			part, ok, err := regionBetween(host, 3, ".amazonaws.com")
			if err != nil {
				return "", err
			}
			if ok && part != "" && part != "accelerate" {
				return part, nil
			}
		}
		return s3DefaultRegion, nil
	}
	// 阿里云 OSS：oss-{region}.aliyuncs.com；腾讯云 COS：cos.{region}.myqcloud.com
	for _, provider := range []struct {
		domain, prefix string
	}{{s3EndpointAliyun, "oss-"}, {s3EndpointTencent, "cos."}} {
		if strings.Contains(host, provider.domain) && strings.HasPrefix(host, provider.prefix) {
			part, ok, err := regionBetween(host, len(provider.prefix), "."+provider.domain)
			if err != nil {
				return "", err
			}
			if ok && part != "" {
				return part, nil
			}
		}
	}
	// MinIO、RustFS、七牛云等
	return s3DefaultRegion, nil
}

// regionBetween 取 host 从 begin 到 marker 第一次出现之前的部分；没有 marker 时 ok 为 false（Java 先判断 contains）。
// 起点在终点之后时同 Java `String#substring` 抛 StringIndexOutOfBoundsException，返回错误。
func regionBetween(host string, begin int, marker string) (string, bool, error) {
	end := strings.Index(host, marker)
	if end < 0 {
		return "", false, nil
	}
	if begin > end {
		return "", false, fmt.Errorf("StringIndexOutOfBoundsException: begin %d, end %d, length %d", begin, end, len(host))
	}
	return host[begin:end], true, nil
}

func (c s3Client) id() int64 { return c.configID }

// upload S3FileClient#upload：先边读边写到本地临时文件，再按实际长度单次上传，不把整个文件读入内存（Java 因关闭分块编码
// 同样先落临时文件）。可携带脚本的类型（SVG、HTML、XML）加 `Content-Disposition: attachment`，直链打开时按附件下载。
// 返回 presignGet(path)：公开访问为拼接的地址，私有访问为 24 小时的预签名地址。
func (c s3Client) upload(ctx context.Context, content io.Reader, path, contentType string, _ *int64) (string, error) {
	temp, err := os.CreateTemp("", "yudao-s3-*")
	if err != nil {
		return "", err
	}
	defer func() {
		_ = temp.Close()
		_ = os.Remove(temp.Name())
	}()
	size, err := io.Copy(temp, content)
	if err != nil {
		return "", err
	}
	if _, err := temp.Seek(0, io.SeekStart); err != nil {
		return "", err
	}
	options := minio.PutObjectOptions{ContentType: contentType}
	if filetype.IsScriptable(contentType) {
		options.ContentDisposition = "attachment"
	}
	if _, err := c.client.PutObject(ctx, c.bucket, path, temp, size, options); err != nil {
		return "", fmt.Errorf("上传到 S3 失败: %w", err)
	}
	return c.presignGet(ctx, path, nil)
}

// delete S3FileClient#delete：S3 的删除对不存在的对象同样成功。
func (c s3Client) delete(ctx context.Context, path string) error {
	if err := c.client.RemoveObject(ctx, c.bucket, path, minio.RemoveObjectOptions{}); err != nil {
		return fmt.Errorf("删除 S3 对象失败: %w", err)
	}
	return nil
}

// open S3FileClient#getStream：对象不存在时 Java 的 SDK 抛 NoSuchKeyException（不返回 null），所以这里同样返回错误，
// 下载接口按系统异常处理，不是 404。读完关闭流释放连接。
func (c s3Client) open(ctx context.Context, path string) (io.ReadCloser, error) {
	object, err := c.client.GetObject(ctx, c.bucket, path, minio.GetObjectOptions{})
	if err != nil {
		return nil, fmt.Errorf("读取 S3 对象失败: %w", err)
	}
	// GetObject 是惰性的，Stat 发出请求并在对象不存在、没有权限等情况下返回错误
	if _, err := object.Stat(); err != nil {
		_ = object.Close()
		return nil, fmt.Errorf("读取 S3 对象失败: %w", err)
	}
	return object, nil
}

// presignPut S3FileClient#presignPutUrl：PUT 预签名，24 小时。
func (c s3Client) presignPut(ctx context.Context, path string) (string, error) {
	if c.presignErr != nil {
		return "", c.presignErr
	}
	signed, err := c.presigner.PresignedPutObject(ctx, c.bucket, path, s3PresignExpiry)
	if err != nil {
		return "", fmt.Errorf("生成 S3 预签名上传地址失败: %w", err)
	}
	return signed.String(), nil
}

// objectName S3FileClient#presignGetUrl 的第 1 步：以 domain、presignDomain 加 `/` 开头的完整地址去掉域名、查询串与片段，
// 再按 URL 路径解码（`+` 保持字面）还原对象名；其它输入按已经是未编码的对象名。
func (c s3Client) objectName(rawURL string) (string, error) {
	var domain string
	switch {
	case strings.HasPrefix(rawURL, c.domain+"/"):
		domain = c.domain
	case c.presignDomain != "" && strings.HasPrefix(rawURL, c.presignDomain+"/"):
		domain = c.presignDomain
	default:
		return rawURL, nil
	}
	return decodeURLPath(removeURLPathQueryAndFragment(strings.TrimPrefix(rawURL, domain+"/")))
}

// presignGet S3FileClient#presignGetUrl：公开访问返回 `domain/按段编码的对象名`，不签名；私有访问返回 GET 预签名地址，
// 有效期默认 24 小时，对象名的扩展名是 SVG、HTML、XML 等可携带脚本的类型时带 `response-content-disposition=attachment`。
func (c s3Client) presignGet(ctx context.Context, rawURL string, expirationSeconds *int64) (string, error) {
	path, err := c.objectName(rawURL)
	if err != nil {
		return "", err
	}
	if c.public {
		return c.domain + "/" + encodeURLPath(path), nil
	}
	if c.presignErr != nil {
		return "", c.presignErr
	}
	expiry := s3PresignExpiry
	if expirationSeconds != nil {
		expiry = time.Duration(*expirationSeconds) * time.Second
	}
	var params url.Values
	if filetype.IsScriptable(filetype.DetectByName(path)) {
		params = url.Values{"response-content-disposition": {"attachment"}}
	}
	signed, err := c.presigner.PresignedGetObject(ctx, c.bucket, path, expiry, params)
	if err != nil {
		return "", fmt.Errorf("生成 S3 预签名读取地址失败: %w", err)
	}
	return signed.String(), nil
}
