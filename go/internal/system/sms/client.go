package sms

// 五个短信渠道的客户端，对应 Java framework/sms/core/client/impl 下的 AliyunSmsClient、TencentSmsClient、HuaweiSmsClient、
// QiniuSmsClient、DebugDingTalkSmsClient 与 SmsClientFactoryImpl#createSmsClient。
//
// 请求的地址、头、请求体与签名逐步对照 Java 源码，时间与随机数由 ClientOptions 提供，单测用固定值与 Java 实测输出
// （output/probes/sms/vectors.txt）逐字节比对。与 Java 一致，不看响应状态码，按响应体 JSON 解析；传输失败只返回固定的阶段
// 文案，不带请求地址（钉钉的 access_token 在 URL 里）与底层错误链。

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"

	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
)

// ClientOptions 创建客户端时的可替换项，零值即生产配置。
type ClientOptions struct {
	// HTTP 发请求用的客户端，nil 时用 NewHTTPClient()。
	HTTP *http.Client
	// Location 回调里 Java LocalDateTime 墙上时间所在的时区，nil 时用 time.Local。
	Location *time.Location
	// Now 签名用的当前时间，nil 时用 time.Now。
	Now func() time.Time
	// UUID 阿里云签名随机数与钉钉模拟短信的流水号（Java IdUtil.randomUUID、StrUtil.uuid），nil 时生成随机 UUID v4。
	UUID func() string
	// RewriteURL 测试用：把渠道地址改成本地地址，路径与查询串保持不变；请求的 Host 头仍是渠道的域名（同 Java 签名里的值）。
	RewriteURL func(string) string
}

// NewHTTPClient 渠道请求用的 HTTP 客户端：连接 10 秒、整体 30 秒超时（Hutool 默认不限时），不跟随重定向（签名过的请求
// 不应转发到别的地址）。
func NewHTTPClient() *http.Client {
	return &http.Client{
		Timeout: 30 * time.Second,
		Transport: &http.Transport{
			Proxy:               http.ProxyFromEnvironment,
			DialContext:         (&net.Dialer{Timeout: 10 * time.Second}).DialContext,
			TLSHandshakeTimeout: 10 * time.Second,
			MaxIdleConns:        16,
			IdleConnTimeout:     60 * time.Second,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// NewClient 按渠道编码创建客户端，参数断言与异常文案同 Java 各构造函数。
func NewClient(p ChannelProperties, opts ClientOptions) (Client, error) {
	switch p.Code {
	case enums.SmsChannelAliyun, enums.SmsChannelDebugDingTalk, enums.SmsChannelTencent, enums.SmsChannelHuawei, enums.SmsChannelQiniu:
	default:
		// Java：Assert.notNull(channelEnum, String.format("渠道类型(%s) 为空", channelEnum))，此时 channelEnum 为 null
		return nil, illegalArgument("渠道类型(null) 为空")
	}
	base := &baseClient{
		signature:   p.Signature,
		callbackURL: p.CallbackURL,
		httpClient:  opts.HTTP,
		rewrite:     opts.RewriteURL,
		location:    opts.Location,
		now:         opts.Now,
		uuid:        opts.UUID,
	}
	if base.httpClient == nil {
		base.httpClient = NewHTTPClient()
	}
	if base.location == nil {
		base.location = time.Local
	}
	if base.now == nil {
		base.now = time.Now
	}
	if base.uuid == nil {
		base.uuid = randomUUID
	}
	switch p.Code {
	case enums.SmsChannelTencent:
		// 腾讯云先断言 apiSecret，再断言 apiKey
		secret, err := assertNotEmpty(p.APISecret, "apiSecret 不能为空")
		if err != nil {
			return nil, err
		}
		key, err := assertNotEmpty(p.APIKey, "apiKey 不能为空")
		if err != nil {
			return nil, err
		}
		base.apiKey, base.apiSecret = key, secret
		if javaSplitSpaceLen(javaTrim(key)) != 2 {
			return nil, illegalArgument("腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]")
		}
		return &tencentClient{baseClient: base, secretID: subBeforeLastSpace(key), sdkAppID: subAfterLastSpace(key)}, nil
	}
	key, err := assertNotEmpty(p.APIKey, "apiKey 不能为空")
	if err != nil {
		return nil, err
	}
	secret, err := assertNotEmpty(p.APISecret, "apiSecret 不能为空")
	if err != nil {
		return nil, err
	}
	base.apiKey, base.apiSecret = key, secret
	switch p.Code {
	case enums.SmsChannelAliyun:
		return &aliyunClient{baseClient: base}, nil
	case enums.SmsChannelHuawei:
		if javaSplitSpaceLen(javaTrim(key)) != 2 {
			return nil, illegalArgument("华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]")
		}
		return &huaweiClient{baseClient: base, accessKey: subBeforeLastSpace(key), sender: subAfterLastSpace(key)}, nil
	case enums.SmsChannelQiniu:
		return &qiniuClient{baseClient: base}, nil
	}
	return &dingTalkClient{baseClient: base}, nil
}

// assertNotEmpty Hutool Assert.assertNotEmpty(String, message)：null 与空串都不行。
func assertNotEmpty(value *string, message string) (string, error) {
	if value == nil || *value == "" {
		return "", illegalArgument(message)
	}
	return *value, nil
}

// randomUUID UUID.randomUUID().toString()。
func randomUUID() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

// ========== 公共部分 ==========

type baseClient struct {
	apiKey      string
	apiSecret   string
	signature   *string
	callbackURL *string
	httpClient  *http.Client
	rewrite     func(string) string
	location    *time.Location
	now         func() time.Time
	uuid        func() string
}

type httpHeader struct{ name, value string }

// channelError 请求渠道失败，文案按阶段固定，不含请求地址与底层错误。
type channelError struct {
	message string
	timeout bool
}

func (e *channelError) Error() string { return e.message }

// Timeout 是否因超时失败。
func (e *channelError) Timeout() bool { return e.timeout }

var errNotJSON = &channelError{message: "响应不是合法的 JSON"}

// maxResponseBytes 渠道响应体的读取上限，超出按读取失败处理。
const maxResponseBytes = 8 << 20

func classifyTransportError(err error) *channelError {
	var netErr net.Error
	if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &netErr) && netErr.Timeout()) {
		return &channelError{message: "请求短信渠道超时", timeout: true}
	}
	var opErr *net.OpError
	var dnsErr *net.DNSError
	var certErr *tls.CertificateVerificationError
	var unknownAuthority x509.UnknownAuthorityError
	var hostnameErr x509.HostnameError
	var recordErr tls.RecordHeaderError
	switch {
	case errors.As(err, &opErr) && opErr.Op == "dial", errors.As(err, &dnsErr), errors.As(err, &certErr),
		errors.As(err, &unknownAuthority), errors.As(err, &hostnameErr), errors.As(err, &recordErr):
		return &channelError{message: "连接短信渠道失败"}
	}
	return &channelError{message: "请求短信渠道失败"}
}

// roundTrip 发一次请求并返回响应体文本，不看状态码（同 Hutool HttpUtils#post、get）。host 是请求的 Host 头。
func (c *baseClient) roundTrip(ctx context.Context, method, rawURL, host string, headers []httpHeader, body *string) (string, error) {
	target := rawURL
	if c.rewrite != nil {
		target = c.rewrite(rawURL)
	}
	var reader io.Reader
	if body != nil {
		reader = strings.NewReader(*body)
	}
	request, err := http.NewRequestWithContext(ctx, method, target, reader)
	if err != nil {
		return "", &channelError{message: "请求短信渠道失败"}
	}
	request.Host = host
	for _, h := range headers {
		// Host 头由 request.Host 发送（JDK 的 HttpURLConnection 同样忽略显式设置的 Host 头）；其余直接写 map，保持头名的
		// 大小写与 Java 一致
		if strings.EqualFold(h.name, "host") {
			continue
		}
		request.Header[h.name] = []string{h.value}
	}
	response, err := c.httpClient.Do(request)
	if err != nil {
		return "", classifyTransportError(err)
	}
	defer response.Body.Close()
	data, err := io.ReadAll(io.LimitReader(response.Body, maxResponseBytes+1))
	if err != nil {
		var netErr net.Error
		if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &netErr) && netErr.Timeout()) {
			return "", &channelError{message: "请求短信渠道超时", timeout: true}
		}
		return "", &channelError{message: "读取短信渠道响应失败"}
	}
	if len(data) > maxResponseBytes {
		return "", &channelError{message: "读取短信渠道响应失败"}
	}
	return string(data), nil
}

// requestObject roundTrip 之后按 JSONUtil.parseObj 解析。
func (c *baseClient) requestObject(ctx context.Context, method, rawURL, host string, headers []httpHeader, body *string) (jval, error) {
	text, err := c.roundTrip(ctx, method, rawURL, host, headers, body)
	if err != nil {
		return jval{}, err
	}
	object, err := hutoolParseJSON(text, false)
	if err != nil {
		return jval{}, errNotJSON
	}
	return object, nil
}

func sha256Hex(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

func hmacSHA256(key []byte, text string) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(text))
	return mac.Sum(nil)
}

// jacksonObjectJSON yudao JsonUtils.toJsonString(LinkedHashMap)：按条目顺序写，值按 Jackson 的写法。
func jacksonObjectJSON(entries []KeyValue) string {
	var builder strings.Builder
	builder.WriteByte('{')
	for i, entry := range entries {
		if i > 0 {
			builder.WriteByte(',')
		}
		json.WriteString(&builder, entry.Key)
		builder.WriteByte(':')
		builder.WriteString(entry.Value.JSON())
	}
	builder.WriteByte('}')
	return builder.String()
}

// utcFormat 按 UTC 格式化（Java FastDateFormat 指定 GMT / UTC 时区）。
func utcFormat(t time.Time, layout string) string { return t.UTC().Format(layout) }

// placeWallClock 把 UTC 的墙上时间原样放进配置的时区（Java LocalDateTime 没有时区，库里按服务时区存取）。
func (c *baseClient) placeWallClock(t time.Time) time.Time {
	return time.Date(t.Year(), t.Month(), t.Day(), t.Hour(), t.Minute(), t.Second(), t.Nanosecond(), c.location)
}

// castItem 回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。
func castItem(item jval) (jval, error) {
	if item.kind == jObject {
		return item, nil
	}
	return jval{}, classCastException(javaClassOf(item))
}

// javaClassOf 值在 Hutool 里的 Java 类名（只用于异常消息）。
func javaClassOf(v jval) string {
	switch v.kind {
	case jNull:
		return "cn.hutool.json.JSONNull"
	case jBool:
		return "java.lang.Boolean"
	case jString:
		return "java.lang.String"
	case jInt:
		return "java.lang.Integer"
	case jDecimal:
		return "java.math.BigDecimal"
	case jArray:
		return "cn.hutool.json.JSONArray"
	}
	return "cn.hutool.json.JSONObject"
}

// parseItemArray JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。
func parseItemArray(text string) ([]jval, error) {
	array, err := hutoolParseJSON(text, true)
	if err != nil {
		return nil, err
	}
	items := make([]jval, 0, len(array.items))
	for _, item := range array.items {
		object, err := castItem(item)
		if err != nil {
			return nil, err
		}
		items = append(items, object)
	}
	return items, nil
}

func refOf[T any](value T) *T { return &value }

// receiveTime 取对象某个键的 getLocalDateTime(key, null)。
func (c *baseClient) receiveTime(object jval, key string) *time.Time {
	item, ok := object.get(key)
	if !ok {
		return nil
	}
	return item.localDateTime(c.location, c.now())
}

func (c *baseClient) longOf(object jval, key string) *int64 {
	item, ok := object.get(key)
	if !ok {
		return nil
	}
	return item.long()
}

func (c *baseClient) boolOf(object jval, key string) *bool {
	item, ok := object.get(key)
	if !ok {
		return nil
	}
	return item.boolean()
}

// ========== 阿里云 ==========

const (
	aliyunURL     = "https://dysmsapi.aliyuncs.com"
	aliyunHost    = "dysmsapi.aliyuncs.com"
	aliyunVersion = "2017-05-25"
)

type aliyunClient struct{ *baseClient }

type queryParam struct{ name, value string }

func (c *aliyunClient) SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error) {
	if c.signature == nil || strings.TrimFunc(*c.signature, hutoolBlank) == "" {
		return nil, illegalArgument("短信签名不能为空")
	}
	response, err := c.request(ctx, "SendSms", []queryParam{
		{"PhoneNumbers", mobile},
		{"SignName", *c.signature},
		{"TemplateCode", apiTemplateID},
		{"TemplateParam", jacksonObjectJSON(linkedMapEntries(params))},
		{"OutId", strconv.FormatInt(logID, 10)},
	})
	if err != nil {
		return nil, err
	}
	code := response.strOf("Code")
	return &SendResult{
		Success:      code != nil && *code == "OK",
		SerialNo:     response.strOf("BizId"),
		APIRequestID: response.strOf("RequestId"),
		APICode:      code,
		APIMsg:       response.strOf("Message"),
	}, nil
}

func (c *aliyunClient) ParseReceiveStatus(text string) ([]ReceiveResult, error) {
	items, err := parseItemArray(text)
	if err != nil {
		return nil, err
	}
	results := make([]ReceiveResult, 0, len(items))
	for _, item := range items {
		results = append(results, ReceiveResult{
			Success:     c.boolOf(item, "success"),
			ErrorCode:   item.strOf("err_code"),
			ErrorMsg:    item.strOf("err_msg"),
			Mobile:      item.strOf("phone_number"),
			ReceiveTime: c.receiveTime(item, "report_time"),
			SerialNo:    item.strOf("biz_id"),
			LogID:       c.longOf(item, "out_id"),
		})
	}
	return results, nil
}

func (c *aliyunClient) GetSmsTemplate(ctx context.Context, apiTemplateID string) (*TemplateResult, error) {
	response, err := c.request(ctx, "GetSmsTemplate", []queryParam{{"TemplateCode", apiTemplateID}})
	if err != nil {
		return nil, err
	}
	if code := response.strOf("Code"); code == nil || *code != "OK" {
		return nil, nil
	}
	var status *int
	if item, ok := response.get("TemplateStatus"); ok {
		status = item.integer()
	}
	if status == nil {
		return nil, nullPointer(`Cannot invoke "java.lang.Integer.intValue()" because "templateStatus" is null`)
	}
	var audit int
	switch *status {
	case 0:
		audit = enums.SmsTemplateAuditStatusChecking
	case 1:
		audit = enums.SmsTemplateAuditStatusSuccess
	case 2:
		audit = enums.SmsTemplateAuditStatusFail
	default:
		return nil, illegalArgument(fmt.Sprintf("未知审核状态(%d)", *status))
	}
	return &TemplateResult{
		ID:          response.strOf("TemplateCode"),
		Content:     response.strOf("TemplateContent"),
		AuditStatus: &audit,
		AuditReason: response.strOf("Reason"),
	}, nil
}

// request AliyunSmsClient#request（ACS3-HMAC-SHA256）。
func (c *aliyunClient) request(ctx context.Context, apiName string, query []queryParam) (jval, error) {
	sort.Slice(query, func(i, j int) bool { return query[i].name < query[j].name })
	pairs := make([]string, len(query))
	for i, param := range query {
		pairs[i] = percentCode(param.name) + "=" + percentCode(param.value)
	}
	queryString := strings.Join(pairs, "&")

	// 空请求体，短信 API 是 RPC 接口，参数都在 query 里
	hashedPayload := sha256Hex("")
	// TreeMap 的键顺序：host、x-acs-action、x-acs-content-sha256、x-acs-date、x-acs-signature-nonce、x-acs-version
	headers := []httpHeader{
		{"host", aliyunHost},
		{"x-acs-action", apiName},
		{"x-acs-content-sha256", hashedPayload},
		{"x-acs-date", utcFormat(c.now(), "2006-01-02T15:04:05Z")},
		{"x-acs-signature-nonce", c.uuid()},
		{"x-acs-version", aliyunVersion},
	}
	var canonicalHeaders, signedHeaders strings.Builder
	for _, h := range headers {
		canonicalHeaders.WriteString(h.name + ":" + javaTrim(h.value) + "\n")
		signedHeaders.WriteString(h.name + ";")
	}
	signed := strings.TrimSuffix(signedHeaders.String(), ";")
	canonicalRequest := "POST\n/\n" + queryString + "\n" + canonicalHeaders.String() + "\n" + signed + "\n" + hashedPayload
	stringToSign := "ACS3-HMAC-SHA256\n" + sha256Hex(canonicalRequest)
	signature := hex.EncodeToString(hmacSHA256([]byte(c.apiSecret), stringToSign))
	headers = append(headers,
		httpHeader{"Authorization", "ACS3-HMAC-SHA256 Credential=" + c.apiKey + ", SignedHeaders=" + signed + ", Signature=" + signature},
		// Hutool 的 POST 默认表单类型
		httpHeader{"Content-Type", "application/x-www-form-urlencoded;charset=UTF-8"},
	)
	body := ""
	return c.requestObject(ctx, http.MethodPost, aliyunURL+"?"+queryString, aliyunHost, headers, &body)
}

// ========== 腾讯云 ==========

const (
	tencentHost    = "sms.tencentcloudapi.com"
	tencentVersion = "2021-01-11"
	tencentRegion  = "ap-guangzhou"
)

type tencentClient struct {
	*baseClient
	secretID string
	sdkAppID string
}

func (c *tencentClient) SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error) {
	// TreeMap 的键顺序；SignName 为 null 时 Hutool 不写该键
	var body strings.Builder
	body.WriteString(`{"PhoneNumberSet":[`)
	hutoolQuote(&body, mobile)
	body.WriteString(`]`)
	if c.signature != nil {
		body.WriteString(`,"SignName":`)
		hutoolQuote(&body, *c.signature)
	}
	body.WriteString(`,"SmsSdkAppId":`)
	hutoolQuote(&body, c.sdkAppID)
	body.WriteString(`,"TemplateId":`)
	hutoolQuote(&body, apiTemplateID)
	body.WriteString(`,"TemplateParamSet":[`)
	for i, param := range params {
		if i > 0 {
			body.WriteByte(',')
		}
		hutoolQuote(&body, param.Value.JavaString())
	}
	body.WriteString(`]}`)
	response, err := c.request(ctx, "SendSms", body.String())
	if err != nil {
		return nil, err
	}

	responseResult, err := response.objectOf("Response")
	if err != nil {
		return nil, err
	}
	if responseResult == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONObject.getJSONObject(String)" because "responseResult" is null`)
	}
	failure, err := responseResult.objectOf("Error")
	if err != nil {
		return nil, err
	}
	if failure != nil {
		return &SendResult{
			Success:      false,
			APIRequestID: responseResult.strOf("RequestId"),
			APICode:      failure.strOf("Code"),
			APIMsg:       failure.strOf("Message"),
		}, nil
	}
	statuses, err := responseResult.arrayOf("SendStatusSet")
	if err != nil {
		return nil, err
	}
	if statuses == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null`)
	}
	sendResult, err := statuses.objectAt(0)
	if err != nil {
		return nil, err
	}
	if sendResult == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null`)
	}
	code := sendResult.strOf("Code")
	return &SendResult{
		Success:      code != nil && *code == "Ok",
		APIRequestID: responseResult.strOf("RequestId"),
		SerialNo:     sendResult.strOf("SerialNo"),
		APIMsg:       sendResult.strOf("Message"),
	}, nil
}

func (c *tencentClient) ParseReceiveStatus(text string) ([]ReceiveResult, error) {
	items, err := parseItemArray(text)
	if err != nil {
		return nil, err
	}
	results := make([]ReceiveResult, 0, len(items))
	for _, item := range items {
		status := item.strOf("report_status")
		results = append(results, ReceiveResult{
			Success:     refOf(status != nil && *status == "SUCCESS"),
			ErrorCode:   item.strOf("errmsg"),
			ErrorMsg:    item.strOf("description"),
			Mobile:      item.strOf("mobile"),
			ReceiveTime: c.receiveTime(item, "user_receive_time"),
			SerialNo:    item.strOf("sid"),
		})
	}
	return results, nil
}

func (c *tencentClient) GetSmsTemplate(ctx context.Context, apiTemplateID string) (*TemplateResult, error) {
	// Integer.valueOf(apiTemplateId) 先于请求执行
	templateID, err := javaParseInteger(&apiTemplateID, 32)
	if err != nil {
		return nil, err
	}
	body := `{"International":0,"TemplateIdSet":[` + strconv.FormatInt(templateID, 10) + `]}`
	response, err := c.request(ctx, "DescribeSmsTemplateList", body)
	if err != nil {
		return nil, err
	}

	responseResult, err := response.objectOf("Response")
	if err != nil {
		return nil, err
	}
	if responseResult == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONObject.getJSONArray(String)" because the return value of "cn.hutool.json.JSONObject.getJSONObject(String)" is null`)
	}
	statuses, err := responseResult.arrayOf("DescribeTemplateStatusSet")
	if err != nil {
		return nil, err
	}
	if statuses == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null`)
	}
	statusResult, err := statuses.objectAt(0)
	if err != nil {
		return nil, err
	}
	if statusResult == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONObject.get(Object)" because "statusResult" is null`)
	}
	// 按 Java 的求值顺序：TemplateContent、StatusCode、ReviewReply
	content, err := requiredText(statusResult, "TemplateContent")
	if err != nil {
		return nil, err
	}
	var code *int
	if item, ok := statusResult.get("StatusCode"); ok {
		code = item.integer()
	}
	if code == nil {
		return nil, nullPointer(`Cannot invoke "java.lang.Integer.intValue()" because the return value of "cn.hutool.json.JSONObject.getInt(Object)" is null`)
	}
	var audit int
	switch *code {
	case 1:
		audit = enums.SmsTemplateAuditStatusChecking
	case 0:
		audit = enums.SmsTemplateAuditStatusSuccess
	case -1:
		audit = enums.SmsTemplateAuditStatusFail
	default:
		return nil, illegalArgument(fmt.Sprintf("未知审核状态(%d)", *code))
	}
	reason, err := requiredText(statusResult, "ReviewReply")
	if err != nil {
		return nil, err
	}
	return &TemplateResult{ID: &apiTemplateID, Content: &content, AuditStatus: &audit, AuditReason: &reason}, nil
}

// requiredText statusResult.get(key).toString()：缺少键抛 NullPointerException，值为 JSON null 时是 "null"。
func requiredText(object *jval, key string) (string, error) {
	item, ok := object.get(key)
	if !ok {
		return "", nullPointer(`Cannot invoke "Object.toString()" because the return value of "cn.hutool.json.JSONObject.get(Object)" is null`)
	}
	if text := item.str(); text != nil {
		return *text, nil
	}
	return "null", nil
}

// request TencentSmsClient#request（TC3-HMAC-SHA256）。
func (c *tencentClient) request(ctx context.Context, action, payload string) (jval, error) {
	now := c.now()
	date := utcFormat(now, "2006-01-02")
	timestamp := strconv.FormatInt(now.Unix(), 10)
	canonicalHeaders := "content-type:application/json; charset=utf-8\nhost:" + tencentHost + "\nx-tc-action:" + strings.ToLower(action) + "\n"
	signedHeaders := "content-type;host;x-tc-action"
	canonicalRequest := "POST\n/\n\n" + canonicalHeaders + "\n" + signedHeaders + "\n" + sha256Hex(payload)
	credentialScope := date + "/sms/tc3_request"
	stringToSign := "TC3-HMAC-SHA256\n" + timestamp + "\n" + credentialScope + "\n" + sha256Hex(canonicalRequest)
	secretDate := hmacSHA256([]byte("TC3"+c.apiSecret), date)
	secretService := hmacSHA256(secretDate, "sms")
	secretSigning := hmacSHA256(secretService, "tc3_request")
	signature := hex.EncodeToString(hmacSHA256(secretSigning, stringToSign))
	headers := []httpHeader{
		{"Content-Type", "application/json; charset=utf-8"},
		{"X-TC-Action", action},
		{"X-TC-Timestamp", timestamp},
		{"X-TC-Version", tencentVersion},
		{"X-TC-Region", tencentRegion},
		{"Authorization", "TC3-HMAC-SHA256 Credential=" + c.secretID + "/" + credentialScope + ", SignedHeaders=" + signedHeaders + ", Signature=" + signature},
	}
	return c.requestObject(ctx, http.MethodPost, "https://"+tencentHost, tencentHost, headers, &payload)
}

// ========== 华为云 ==========

const (
	huaweiURL          = "https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1"
	huaweiHost         = "smsapi.cn-north-4.myhuaweicloud.com:443"
	huaweiSignedHeader = "content-type;host;x-sdk-date"
)

type huaweiClient struct {
	*baseClient
	accessKey string
	sender    string
}

// appendToBody HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &）都不写。
func appendToBody(body *strings.Builder, key string, value *string) {
	if value != nil && *value != "" {
		body.WriteString(key)
		body.WriteString(javaURLEncode(*value))
	}
}

func (c *huaweiClient) SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error) {
	var paras strings.Builder
	paras.WriteByte('[')
	for i, param := range params {
		if i > 0 {
			paras.WriteByte(',')
		}
		json.WriteString(&paras, param.Value.JavaString())
	}
	paras.WriteByte(']')
	var body strings.Builder
	appendToBody(&body, "from=", &c.sender)
	appendToBody(&body, "&to=", &mobile)
	appendToBody(&body, "&templateId=", &apiTemplateID)
	appendToBody(&body, "&templateParas=", refOf(paras.String()))
	appendToBody(&body, "&statusCallback=", c.callbackURL)
	appendToBody(&body, "&extend=", refOf(strconv.FormatInt(logID, 10)))
	response, err := c.request(ctx, "/sms/batchSendSms/v1/", http.MethodPost, body.String())
	if err != nil {
		return nil, err
	}

	if !response.containsKey("result") {
		// 例如说：密钥不正确
		return &SendResult{Success: false, APICode: response.strOf("code"), APIMsg: response.strOf("description")}, nil
	}
	item, _ := response.get("result")
	results, err := item.array()
	if err != nil {
		return nil, err
	}
	if results == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null`)
	}
	sendResult, err := results.objectAt(0)
	if err != nil {
		return nil, err
	}
	if sendResult == nil {
		return nil, nullPointer(`Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null`)
	}
	code := response.strOf("code")
	return &SendResult{
		Success:  code != nil && *code == "000000",
		SerialNo: sendResult.strOf("smsMsgId"),
		APICode:  sendResult.strOf("status"),
	}, nil
}

// request HuaweiSmsClient#request（SDK-HMAC-SHA256）。签名用的 uri 末尾带 `/`，实际请求的地址不带（Java 现状）。
func (c *huaweiClient) request(ctx context.Context, uri, method, requestBody string) (jval, error) {
	sdkDate := utcFormat(c.now(), "20060102T150405Z")
	canonicalHeaders := "content-type:application/x-www-form-urlencoded\nhost:" + huaweiHost + "\nx-sdk-date:" + sdkDate + "\n"
	canonicalRequest := method + "\n" + uri + "\n\n" + canonicalHeaders + "\n" + huaweiSignedHeader + "\n" + sha256Hex(requestBody)
	stringToSign := "SDK-HMAC-SHA256\n" + sdkDate + "\n" + sha256Hex(canonicalRequest)
	signature := hex.EncodeToString(hmacSHA256([]byte(c.apiSecret), stringToSign))
	headers := []httpHeader{
		{"Content-Type", "application/x-www-form-urlencoded"},
		{"X-Sdk-Date", sdkDate},
		{"Authorization", "SDK-HMAC-SHA256 Access=" + c.accessKey + ", SignedHeaders=" + huaweiSignedHeader + ", Signature=" + signature},
	}
	return c.requestObject(ctx, method, huaweiURL, huaweiHost, headers, &requestBody)
}

func (c *huaweiClient) ParseReceiveStatus(text string) ([]ReceiveResult, error) {
	params := hutoolDecodeParamMap(text)
	status := params["status"]
	// 按 Java 的求值顺序：updateTime（Instant.parse）先于 extend（Long.valueOf）
	updateTime, err := javaParseInstantUTC(params["updateTime"])
	if err != nil {
		return nil, err
	}
	logID, err := javaParseInteger(params["extend"], 64)
	if err != nil {
		return nil, err
	}
	receiveTime := c.placeWallClock(updateTime)
	return []ReceiveResult{{
		Success:     refOf(status != nil && *status == "DELIVRD"),
		ErrorCode:   status,
		ErrorMsg:    params["statusDesc"],
		Mobile:      params["to"],
		ReceiveTime: &receiveTime,
		SerialNo:    params["smsMsgId"],
		LogID:       &logID,
	}}, nil
}

// GetSmsTemplate 华为的模板查询与发送是两套密钥，Java 不请求渠道，只校验「模板编号 sender」的格式。
func (c *huaweiClient) GetSmsTemplate(_ context.Context, apiTemplateID string) (*TemplateResult, error) {
	if javaSplitSpaceLen(apiTemplateID) != 2 {
		return nil, illegalArgument("格式不正确，需要满足：apiTemplateId sender")
	}
	return &TemplateResult{ID: &apiTemplateID, AuditStatus: refOf(enums.SmsTemplateAuditStatusSuccess)}, nil
}

// hutoolDecodeParamMap HttpUtil.decodeParamMap(text, UTF_8)：不把 `+` 当空格，百分号序列非法时原样保留；带 `?` 时只取其后的
// 部分，纯 URL 为空；`&amp;` 当作 `&`；没有 `=` 的片段值为 nil；键重复时后者覆盖。
func hutoolDecodeParamMap(text string) map[string]*string {
	result := map[string]*string{}
	if strings.TrimFunc(text, hutoolBlank) == "" {
		return result
	}
	if question := strings.Index(text, "?"); question > -1 {
		text = text[question+1:]
		if strings.TrimFunc(text, hutoolBlank) == "" {
			return result
		}
	} else if strings.HasPrefix(text, "http://") || strings.HasPrefix(text, "https://") {
		return result
	}
	add := func(name *string, value string) {
		if name != nil {
			result[percentDecode(*name)] = refOf(percentDecode(value))
		} else {
			result[percentDecode(value)] = nil
		}
	}
	var name *string
	pos := 0
	i := 0
	for ; i < len(text); i++ {
		switch text[i] {
		case '=':
			if name == nil {
				name = refOf(text[pos:i])
				pos = i + 1
			}
		case '&':
			add(name, text[pos:i])
			name = nil
			if i+4 < len(text) && text[i+1:i+5] == "amp;" {
				i += 4
			}
			pos = i + 1
		}
	}
	add(name, text[pos:i])
	return result
}

// percentDecode Hutool URLDecoder.decode(text, UTF_8, false)：只解 %XX，`+` 不变，非法序列保持原样；解出的字节按
// new String(bytes, UTF_8) 解码（不完整的多字节序列整体换成一个 U+FFFD）。
func percentDecode(text string) string {
	if !strings.Contains(text, "%") {
		return text
	}
	data := make([]byte, 0, len(text))
	for i := 0; i < len(text); i++ {
		if text[i] == '%' && i+2 < len(text) {
			if high, low := unhex(text[i+1]), unhex(text[i+2]); high >= 0 && low >= 0 {
				data = append(data, byte(high<<4|low))
				i += 2
				continue
			}
		}
		data = append(data, text[i])
	}
	return web.JavaUTF8(data)
}

func unhex(c byte) int {
	switch {
	case c >= '0' && c <= '9':
		return int(c - '0')
	case c >= 'a' && c <= 'f':
		return int(c-'a') + 10
	case c >= 'A' && c <= 'F':
		return int(c-'A') + 10
	}
	return -1
}

// ========== 七牛云 ==========

const (
	qiniuHost = "sms.qiniuapi.com"
	qiniuURL  = "https://" + qiniuHost
)

type qiniuClient struct{ *baseClient }

func (c *qiniuClient) SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error) {
	bodyText, err := qiniuSendBody(apiTemplateID, mobile, logID, params)
	if err != nil {
		return nil, err
	}
	response, err := c.request(ctx, http.MethodPost, "/v1/message/single", &bodyText)
	if err != nil {
		return nil, err
	}
	if failure := response.strOf("error"); failure != nil && *failure != "" {
		return &SendResult{
			Success:      false,
			APICode:      failure,
			APIRequestID: response.strOf("request_id"),
			APIMsg:       response.strOf("message"),
		}, nil
	}
	return &SendResult{Success: response.containsKey("message_id"), SerialNo: response.strOf("message_id")}, nil
}

// qiniuSendBody 七牛发送请求的 JSON（Hutool JSONUtil.toJsonStr(LinkedHashMap)）。parameters 是 CollStreamUtil.toMap 得到的
// HashMap，Hutool 按它的遍历顺序写出，值为 null 的键不写。
func qiniuSendBody(apiTemplateID, mobile string, logID int64, params []KeyValue) (string, error) {
	var body strings.Builder
	body.WriteString(`{"template_id":`)
	hutoolQuote(&body, apiTemplateID)
	body.WriteString(`,"mobile":`)
	hutoolQuote(&body, mobile)
	body.WriteString(`,"parameters":{`)
	first := true
	for _, entry := range hashMapEntries(params) {
		value, err := fromJavaValue(entry.Value)
		if err != nil {
			return "", err
		}
		if value.kind == jNull {
			continue
		}
		if !first {
			body.WriteByte(',')
		}
		first = false
		hutoolQuote(&body, entry.Key)
		body.WriteByte(':')
		value.writeHutool(&body, true)
	}
	body.WriteString(`},"seq":`)
	hutoolQuote(&body, strconv.FormatInt(logID, 10))
	body.WriteByte('}')
	return body.String(), nil
}

func (c *qiniuClient) GetSmsTemplate(ctx context.Context, apiTemplateID string) (*TemplateResult, error) {
	response, err := c.request(ctx, http.MethodGet, "/v1/template/"+apiTemplateID, nil)
	if err != nil {
		return nil, err
	}
	id := response.strOf("id")
	content := response.strOf("template")
	audit, err := convertQiniuAuditStatus(response.strOf("audit_status"))
	if err != nil {
		return nil, err
	}
	return &TemplateResult{ID: id, Content: content, AuditStatus: &audit, AuditReason: response.strOf("reject_reason")}, nil
}

// convertQiniuAuditStatus QiniuSmsClient#convertSmsTemplateAuditStatus。未知状态的文案沿用 Java 里的
// String.format("未知审核状态(%str)", status)：`%s` 之后多出字面量 "tr"。
func convertQiniuAuditStatus(status *string) (int, error) {
	if status == nil {
		return 0, nullPointer(`Cannot invoke "String.hashCode()" because "<local2>" is null`)
	}
	switch *status {
	case "passed":
		return enums.SmsTemplateAuditStatusSuccess, nil
	case "reviewing":
		return enums.SmsTemplateAuditStatusChecking, nil
	case "rejected":
		return enums.SmsTemplateAuditStatusFail, nil
	}
	return 0, illegalArgument("未知审核状态(" + *status + "tr)")
}

// request QiniuSmsClient#request：body 为 nil 表示没有请求体（GET）。
func (c *qiniuClient) request(ctx context.Context, method, path string, body *string) (jval, error) {
	signDate := utcFormat(c.now(), "20060102T150405Z")
	signedBody := ""
	if body != nil {
		signedBody = *body
	}
	headers := []httpHeader{
		{"HOST", qiniuHost},
		{"Authorization", c.sign(method, path, signedBody, signDate)},
		{"Content-Type", "application/json"},
		{"X-Qiniu-Date", signDate},
	}
	return c.requestObject(ctx, method, qiniuURL+path, qiniuHost, headers, body)
}

// sign QiniuSmsClient#getSignature：HMAC-SHA1 的 URL 安全 Base64（Hutool digestBase64(data, true) 不带填充）。
func (c *qiniuClient) sign(method, path, body, signDate string) string {
	data := strings.ToUpper(method) + " " + path + "\nHost: " + qiniuHost + "\nContent-Type: application/json\nX-Qiniu-Date: " + signDate + "\n\n"
	if body != "" {
		data += body
	}
	mac := hmac.New(sha1.New, []byte(c.apiSecret))
	mac.Write([]byte(data))
	return "Qiniu " + c.apiKey + ":" + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (c *qiniuClient) ParseReceiveStatus(text string) ([]ReceiveResult, error) {
	status, err := hutoolParseJSON(text, false)
	if err != nil {
		return nil, err
	}
	items, err := status.arrayOf("items")
	if err != nil {
		return nil, err
	}
	results := []ReceiveResult{}
	if items == nil {
		return results, nil
	}
	for _, element := range items.items {
		item, err := castItem(element)
		if err != nil {
			return nil, err
		}
		state := item.strOf("status")
		result := ReceiveResult{
			Success:  refOf(state != nil && *state == "DELIVRD"),
			ErrorMsg: state,
			Mobile:   item.strOf("mobile"),
		}
		// LocalDateTimeUtils.ofEpochSecond(statusObj.getLong("delivrd_at"))：null 拆箱抛 NullPointerException
		delivered := c.longOf(item, "delivrd_at")
		if delivered == nil {
			return nil, nullPointer(`Cannot invoke "java.lang.Long.longValue()" because the return value of "cn.hutool.json.JSONObject.getLong(Object)" is null`)
		}
		if *delivered < -31557014167219200 || *delivered > 31556889864403199 {
			return nil, &JavaError{Class: "DateTimeException", Message: "Instant exceeds minimum or maximum instant"}
		}
		receiveTime := time.Unix(*delivered, 0).In(c.location)
		result.ReceiveTime = &receiveTime
		result.SerialNo = item.strOf("message_id")
		result.LogID = c.longOf(item, "seq")
		results = append(results, result)
	}
	return results, nil
}

// ========== 钉钉（调试） ==========

type dingTalkClient struct{ *baseClient }

func (c *dingTalkClient) SendSms(ctx context.Context, logID int64, mobile, apiTemplateID string, params []KeyValue) (*SendResult, error) {
	// 请求地址：sign 不做 URL 编码，同 Java（String.format 直接拼接）
	timestamp := c.now().UnixMilli()
	signData := hmacSHA256([]byte(c.apiSecret), strconv.FormatInt(timestamp, 10)+"\n"+c.apiSecret)
	sign := base64.StdEncoding.EncodeToString(signData)
	requestURL := fmt.Sprintf("https://oapi.dingtalk.com/%s?access_token=%s&timestamp=%d&sign=%s", "robot/send", c.apiKey, timestamp, sign)

	// 内容：模板参数是 LinkedHashMap#toString
	entries := linkedMapEntries(params)
	pairs := make([]string, len(entries))
	for i, entry := range entries {
		pairs[i] = entry.Key + "=" + entry.Value.JavaString()
	}
	content := fmt.Sprintf("【模拟短信】\n手机号：%s\n短信日志编号：%d\n模板参数：{%s}", mobile, logID, strings.Join(pairs, ", "))
	// 请求体是 java.util.HashMap，Jackson 按它的遍历顺序写出
	var root javaHashMap[string]
	root.put("msgtype", `"text"`)
	root.put("text", `{"content":`+json.Quote(content)+`}`)
	var body strings.Builder
	body.WriteByte('{')
	first := true
	root.each(func(key, value string) {
		if !first {
			body.WriteByte(',')
		}
		first = false
		body.WriteString(json.Quote(key) + ":" + value)
	})
	body.WriteByte('}')

	bodyText := body.String()
	headers := []httpHeader{{"Content-Type", "application/json;charset=UTF-8"}}
	text, err := c.roundTrip(ctx, http.MethodPost, requestURL, "oapi.dingtalk.com", headers, &bodyText)
	if err != nil {
		return nil, err
	}
	// JsonUtils.parseObject(text, Map.class)：空串为 null，其余必须是 JSON 对象（或字面量 null）
	var errorCode, errorMsg *string
	if text != "" {
		response, err := json.Parse([]byte(text), 0)
		if err != nil || (response.Kind() != json.Object && response.Kind() != json.Null) {
			return nil, errNotJSON
		}
		errorCode = mapGetStr(response, "errcode")
		errorMsg = mapGetStr(response, "errorMsg")
	}
	return &SendResult{
		Success:  errorCode != nil && *errorCode == "0",
		SerialNo: refOf(c.uuid()),
		APICode:  errorCode,
		APIMsg:   errorMsg,
	}, nil
}

// mapGetStr Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 nil，其余是 Java 的 toString。
func mapGetStr(object json.Value, key string) *string {
	item := object.Get(key)
	if item.IsNull() {
		return nil
	}
	return refOf(item.JavaString())
}

func (c *dingTalkClient) ParseReceiveStatus(string) ([]ReceiveResult, error) {
	return nil, &JavaError{Class: "UnsupportedOperationException", Message: "模拟短信客户端，暂时无需解析回调"}
}

func (c *dingTalkClient) GetSmsTemplate(_ context.Context, apiTemplateID string) (*TemplateResult, error) {
	return &TemplateResult{ID: &apiTemplateID, Content: refOf(""), AuditStatus: refOf(enums.SmsTemplateAuditStatusSuccess), AuditReason: refOf("")}, nil
}
