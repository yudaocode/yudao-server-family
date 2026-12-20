package sms

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/util/json"
	"yudao-server-family/go/internal/system/enums"
)

// javaVectors 是 output/probes/sms/SmsSignProbe.java 按各客户端源码逐行转写后的输出（vectors.txt），固定了时间、随机数与密钥：
// 阿里云、华为云、七牛云的时间为 2026-12-05T04:05:06Z，腾讯云与钉钉为 2025-12-05T04:05:06Z（毫秒 1764907506000）。
const javaVectors = `ALIYUN_QUERY=OutId=1024&PhoneNumbers=15601691300&SignName=%E8%8A%8B%E9%81%93%E6%BA%90%E7%A0%81&TemplateCode=SMS_207945135&TemplateParam=%7B%22code%22%3A9527%2C%22name%22%3A%22%E8%8A%8B%20%E9%81%93%2A~%22%7D
ALIYUN_AUTH=ACS3-HMAC-SHA256 Credential=LTAIkey, SignedHeaders=host;x-acs-action;x-acs-content-sha256;x-acs-date;x-acs-signature-nonce;x-acs-version, Signature=9c2ad970ff680809f2670eac5ad4d997eb21eca66964f2ec303cb3c1aaba6251
TENCENT_BODY={"PhoneNumberSet":["15601691300"],"SignName":"芋道源码","SmsSdkAppId":"1400000001","TemplateId":"1234567","TemplateParamSet":["9527","芋 道"]}
TENCENT_AUTH=TC3-HMAC-SHA256 Credential=AKIDsecretId/2025-12-05/sms/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=1d2d30911da5ad4013ce3d455fdd2dbfddaedbf1d56253a170157a9fa163580d
TENCENT_TEMPLATE_BODY={"International":0,"TemplateIdSet":[1234567]}
HUAWEI_BODY=from=8824000001&to=15601691300&templateId=tpl+id&templateParas=%5B%229527%22%2C%22%E8%8A%8B+%E9%81%93%22%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=1024
HUAWEI_AUTH=SDK-HMAC-SHA256 Access=hwAppKey, SignedHeaders=content-type;host;x-sdk-date, Signature=0cd72680354351f6c1006cc83d5144c190bf7a89e86d69dd2aa78db6ca6ca112
QINIU_BODY={"template_id":"tpl-1","mobile":"15601691300","parameters":{"code":9527,"name":"芋 道"},"seq":"1024"}
QINIU_AUTH=Qiniu qnAccess:alYPgdF97vugJbHqxmfOKbL-xZQ
QINIU_GET_AUTH=Qiniu qnAccess:Gdk0qEf3sBXb-39-rEnUD_HxL-I
DINGTALK_SIGN=rnI53A1TVzN+hVwpm7w9KhCQ3iP0DbTrq+FOlYYDsdI=
DINGTALK_CONTENT=【模拟短信】\n手机号：15601691300\n短信日志编号：1024\n模板参数：{code=9527, name=芋 道}
`

func vector(t *testing.T, name string) string {
	t.Helper()
	for _, line := range strings.Split(javaVectors, "\n") {
		if key, value, ok := strings.Cut(line, "="); ok && key == name {
			return value
		}
	}
	t.Fatalf("没有向量 %s", name)
	return ""
}

var (
	shanghai       = mustLocation("Asia/Shanghai")
	aliyunTime     = time.Date(2026, 12, 5, 4, 5, 6, 0, time.UTC)
	tencentTime    = time.Date(2025, 12, 5, 4, 5, 6, 0, time.UTC)
	fixedNonce     = "0f8fad5b-d9cb-469f-a165-70867728950e"
	fixedSerialNo  = "11111111-2222-4333-8444-555555555555"
	secretMarker   = "SECRET_TOKEN_123"
	errNotJSONText = "响应不是合法的 JSON"
)

func mustLocation(name string) *time.Location {
	location, err := time.LoadLocation(name)
	if err != nil {
		return time.FixedZone(name, 8*3600)
	}
	return location
}

// ========== 假渠道服务 ==========

type capturedRequest struct {
	method     string
	host       string
	requestURI string
	path       string
	rawQuery   string
	body       string
	header     http.Header
}

type fakeChannel struct {
	t        *testing.T
	server   *httptest.Server
	mu       sync.Mutex
	requests []capturedRequest
	handler  func(w http.ResponseWriter, r *http.Request)
}

// newFakeChannel 起一个本地 HTTP 服务；response 为 nil 时回 200 与空 JSON 对象。
func newFakeChannel(t *testing.T, handler func(w http.ResponseWriter, r *http.Request)) *fakeChannel {
	t.Helper()
	fake := &fakeChannel{t: t, handler: handler}
	fake.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		fake.mu.Lock()
		fake.requests = append(fake.requests, capturedRequest{
			method:     r.Method,
			host:       r.Host,
			requestURI: r.RequestURI,
			path:       r.URL.Path,
			rawQuery:   r.URL.RawQuery,
			body:       string(body),
			header:     r.Header.Clone(),
		})
		fake.mu.Unlock()
		if fake.handler != nil {
			fake.handler(w, r)
			return
		}
		_, _ = io.WriteString(w, "{}")
	}))
	t.Cleanup(fake.server.Close)
	return fake
}

// respondJSON 固定回复一段文本。
func respondJSON(status int, body string) func(w http.ResponseWriter, r *http.Request) {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(status)
		_, _ = io.WriteString(w, body)
	}
}

func (f *fakeChannel) rewrite(raw string) string {
	rest := raw[strings.Index(raw, "://")+3:]
	if i := strings.IndexAny(rest, "/?"); i >= 0 {
		return f.server.URL + rest[i:]
	}
	return f.server.URL
}

func (f *fakeChannel) count() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.requests)
}

func (f *fakeChannel) last() capturedRequest {
	f.t.Helper()
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.requests) == 0 {
		f.t.Fatal("渠道没有收到请求")
	}
	return f.requests[len(f.requests)-1]
}

func (f *fakeChannel) options(now time.Time) ClientOptions {
	return ClientOptions{
		Location:   shanghai,
		Now:        func() time.Time { return now },
		UUID:       func() string { return fixedNonce },
		RewriteURL: f.rewrite,
	}
}

func str(value string) *string { return &value }

func newTestClient(t *testing.T, fake *fakeChannel, now time.Time, props ChannelProperties) Client {
	t.Helper()
	client, err := NewClient(props, fake.options(now))
	if err != nil {
		t.Fatal(err)
	}
	return client
}

func params(t *testing.T, pairs ...string) []KeyValue {
	t.Helper()
	var result []KeyValue
	for i := 0; i+1 < len(pairs); i += 2 {
		result = append(result, KeyValue{Key: pairs[i], Value: mustJavaValue(t, pairs[i+1])})
	}
	return result
}

func aliyunProps() ChannelProperties {
	return ChannelProperties{ID: 1, Code: enums.SmsChannelAliyun, Signature: str("芋道源码"), APIKey: str("LTAIkey"), APISecret: str("aliSecret")}
}

func tencentProps() ChannelProperties {
	return ChannelProperties{ID: 2, Code: enums.SmsChannelTencent, Signature: str("芋道源码"), APIKey: str("AKIDsecretId 1400000001"), APISecret: str("tcSecret")}
}

func huaweiProps() ChannelProperties {
	return ChannelProperties{ID: 3, Code: enums.SmsChannelHuawei, Signature: str("sign"), APIKey: str("hwAppKey 8824000001"), APISecret: str("hwSecret"),
		CallbackURL: str("https://example.com/cb?a=1")}
}

func qiniuProps() ChannelProperties {
	return ChannelProperties{ID: 4, Code: enums.SmsChannelQiniu, APIKey: str("qnAccess"), APISecret: str("qnSecret")}
}

func dingTalkProps() ChannelProperties {
	return ChannelProperties{ID: 5, Code: enums.SmsChannelDebugDingTalk, APIKey: str(secretMarker), APISecret: str("SECdingSecret")}
}

func describeString(value *string) string {
	if value == nil {
		return "nil"
	}
	return strconv.Quote(*value)
}

func describeSend(r *SendResult) string {
	return strings.Join([]string{strconv.FormatBool(r.Success), describeString(r.APICode), describeString(r.APIMsg),
		describeString(r.APIRequestID), describeString(r.SerialNo)}, " ")
}

func describeTemplate(r *TemplateResult) string {
	if r == nil {
		return "<nil>"
	}
	status := "nil"
	if r.AuditStatus != nil {
		status = strconv.Itoa(*r.AuditStatus)
	}
	return strings.Join([]string{describeString(r.ID), describeString(r.Content), status, describeString(r.AuditReason)}, " ")
}

func describeReceive(r ReceiveResult) string {
	success, receiveTime, logID := "nil", "nil", "nil"
	if r.Success != nil {
		success = strconv.FormatBool(*r.Success)
	}
	if r.ReceiveTime != nil {
		receiveTime = javaLocalDateTimeString(*r.ReceiveTime) + "@" + r.ReceiveTime.Location().String()
	}
	if r.LogID != nil {
		logID = strconv.FormatInt(*r.LogID, 10)
	}
	return strings.Join([]string{success, describeString(r.ErrorCode), describeString(r.ErrorMsg), describeString(r.Mobile),
		receiveTime, describeString(r.SerialNo), logID}, " ")
}

func errorClass(err error) string {
	var javaErr *JavaError
	if errors.As(err, &javaErr) {
		return javaErr.Class + ": " + javaErr.Message
	}
	return "<" + err.Error() + ">"
}

func wantError(t *testing.T, err error, want string) {
	t.Helper()
	if err == nil {
		t.Fatalf("应报错 %s", want)
	}
	if got := errorClass(err); !strings.HasPrefix(got, want) {
		t.Fatalf("错误 %q，期望以 %q 开头", got, want)
	}
}

// ========== 与 Java 签名向量逐字节比对 ==========

func TestAliyunSendMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"Code":"OK","Message":"OK","BizId":"b1","RequestId":"r1"}`))
	client := newTestClient(t, fake, aliyunTime, aliyunProps())
	result, err := client.SendSms(context.Background(), 1024, "15601691300", "SMS_207945135", params(t, "code", "9527", "name", `"芋 道*~"`))
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	if got.rawQuery != vector(t, "ALIYUN_QUERY") {
		t.Errorf("查询串\n得到 %s\nJava %s", got.rawQuery, vector(t, "ALIYUN_QUERY"))
	}
	if auth := got.header.Get("Authorization"); auth != vector(t, "ALIYUN_AUTH") {
		t.Errorf("Authorization\n得到 %s\nJava %s", auth, vector(t, "ALIYUN_AUTH"))
	}
	if got.method != http.MethodPost || got.host != "dysmsapi.aliyuncs.com" || got.path != "/" || got.body != "" {
		t.Errorf("请求 %s %s %s %q", got.method, got.host, got.path, got.body)
	}
	for name, want := range map[string]string{
		"X-Acs-Action":          "SendSms",
		"X-Acs-Version":         "2017-05-25",
		"X-Acs-Date":            "2026-12-05T04:05:06Z",
		"X-Acs-Signature-Nonce": fixedNonce,
		"X-Acs-Content-Sha256":  "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
		"Content-Type":          "application/x-www-form-urlencoded;charset=UTF-8",
	} {
		if value := got.header.Get(name); value != want {
			t.Errorf("头 %s = %q，期望 %q", name, value, want)
		}
	}
	if want := `true "OK" "OK" "r1" "b1"`; describeSend(result) != want {
		t.Errorf("结果 %s", describeSend(result))
	}
}

func TestTencentSendMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"Response":{"SendStatusSet":[{"SerialNo":"s1","PhoneNumber":"+8615601691300","Fee":1,"Code":"Ok","Message":"send success"}],"RequestId":"r1"}}`))
	client := newTestClient(t, fake, tencentTime, tencentProps())
	result, err := client.SendSms(context.Background(), 1024, "15601691300", "1234567", params(t, "code", "9527", "name", `"芋 道"`))
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	if got.body != vector(t, "TENCENT_BODY") {
		t.Errorf("请求体\n得到 %s\nJava %s", got.body, vector(t, "TENCENT_BODY"))
	}
	if auth := got.header.Get("Authorization"); auth != vector(t, "TENCENT_AUTH") {
		t.Errorf("Authorization\n得到 %s\nJava %s", auth, vector(t, "TENCENT_AUTH"))
	}
	if got.method != http.MethodPost || got.host != "sms.tencentcloudapi.com" || got.path != "/" {
		t.Errorf("请求 %s %s %s", got.method, got.host, got.path)
	}
	for name, want := range map[string]string{
		"Content-Type":   "application/json; charset=utf-8",
		"X-Tc-Action":    "SendSms",
		"X-Tc-Timestamp": "1764907506",
		"X-Tc-Version":   "2021-01-11",
		"X-Tc-Region":    "ap-guangzhou",
	} {
		if value := got.header.Get(name); value != want {
			t.Errorf("头 %s = %q，期望 %q", name, value, want)
		}
	}
	if want := `true nil "send success" "r1" "s1"`; describeSend(result) != want {
		t.Errorf("结果 %s", describeSend(result))
	}
}

func TestTencentTemplateBodyMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"Response":{"DescribeTemplateStatusSet":[{"TemplateId":1234567,"TemplateContent":"验证码{1}","StatusCode":0,"ReviewReply":""}],"RequestId":"r"}}`))
	client := newTestClient(t, fake, tencentTime, tencentProps())
	result, err := client.GetSmsTemplate(context.Background(), "1234567")
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	if got.body != vector(t, "TENCENT_TEMPLATE_BODY") {
		t.Errorf("请求体 %s，Java %s", got.body, vector(t, "TENCENT_TEMPLATE_BODY"))
	}
	if got.header.Get("X-Tc-Action") != "DescribeSmsTemplateList" {
		t.Errorf("X-TC-Action = %q", got.header.Get("X-Tc-Action"))
	}
	if want := `"1234567" "验证码{1}" 2 ""`; describeTemplate(result) != want {
		t.Errorf("结果 %s", describeTemplate(result))
	}
}

func TestHuaweiSendMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"code":"000000","description":"Success","result":[{"total":1,"originTo":"+8615601691300","createTime":"2026-12-05T04:05:06Z","from":"8824000001","smsMsgId":"m1","countryId":"CN","status":"000000"}]}`))
	client := newTestClient(t, fake, aliyunTime, huaweiProps())
	result, err := client.SendSms(context.Background(), 1024, "15601691300", "tpl id", params(t, "code", "9527", "name", `"芋 道"`))
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	if got.body != vector(t, "HUAWEI_BODY") {
		t.Errorf("请求体\n得到 %s\nJava %s", got.body, vector(t, "HUAWEI_BODY"))
	}
	if auth := got.header.Get("Authorization"); auth != vector(t, "HUAWEI_AUTH") {
		t.Errorf("Authorization\n得到 %s\nJava %s", auth, vector(t, "HUAWEI_AUTH"))
	}
	if got.method != http.MethodPost || got.host != "smsapi.cn-north-4.myhuaweicloud.com:443" || got.path != "/sms/batchSendSms/v1" {
		t.Errorf("请求 %s %s %s", got.method, got.host, got.path)
	}
	if got.header.Get("X-Sdk-Date") != "20261205T040506Z" || got.header.Get("Content-Type") != "application/x-www-form-urlencoded" {
		t.Errorf("头 %v", got.header)
	}
	if want := `true "000000" nil nil "m1"`; describeSend(result) != want {
		t.Errorf("结果 %s", describeSend(result))
	}
}

func TestQiniuMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"message_id":"m1"}`))
	client := newTestClient(t, fake, aliyunTime, qiniuProps())
	result, err := client.SendSms(context.Background(), 1024, "15601691300", "tpl-1", params(t, "code", "9527", "name", `"芋 道"`))
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	if got.body != vector(t, "QINIU_BODY") {
		t.Errorf("请求体\n得到 %s\nJava %s", got.body, vector(t, "QINIU_BODY"))
	}
	if auth := got.header.Get("Authorization"); auth != vector(t, "QINIU_AUTH") {
		t.Errorf("Authorization\n得到 %s\nJava %s", auth, vector(t, "QINIU_AUTH"))
	}
	if got.method != http.MethodPost || got.host != "sms.qiniuapi.com" || got.path != "/v1/message/single" ||
		got.header.Get("X-Qiniu-Date") != "20261205T040506Z" || got.header.Get("Content-Type") != "application/json" {
		t.Errorf("请求 %s %s %s %v", got.method, got.host, got.path, got.header)
	}
	if want := `true nil nil nil "m1"`; describeSend(result) != want {
		t.Errorf("结果 %s", describeSend(result))
	}

	// 模板查询：GET，签名里没有请求体
	fake.handler = respondJSON(200, `{"id":"tpl-1","template":"验证码${code}","audit_status":"passed","reject_reason":""}`)
	template, err := client.GetSmsTemplate(context.Background(), "tpl-1")
	if err != nil {
		t.Fatal(err)
	}
	got = fake.last()
	if auth := got.header.Get("Authorization"); auth != vector(t, "QINIU_GET_AUTH") {
		t.Errorf("GET Authorization\n得到 %s\nJava %s", auth, vector(t, "QINIU_GET_AUTH"))
	}
	if got.method != http.MethodGet || got.path != "/v1/template/tpl-1" || got.body != "" {
		t.Errorf("GET 请求 %s %s %q", got.method, got.path, got.body)
	}
	if want := `"tpl-1" "验证码${code}" 2 ""`; describeTemplate(template) != want {
		t.Errorf("模板 %s", describeTemplate(template))
	}
}

func TestDingTalkMatchesJavaVector(t *testing.T) {
	fake := newFakeChannel(t, respondJSON(200, `{"errcode":0,"errmsg":"ok"}`))
	opts := fake.options(tencentTime)
	opts.UUID = func() string { return fixedSerialNo }
	client, err := NewClient(dingTalkProps(), opts)
	if err != nil {
		t.Fatal(err)
	}
	result, err := client.SendSms(context.Background(), 1024, "15601691300", "ignored", params(t, "code", "9527", "name", `"芋 道"`))
	if err != nil {
		t.Fatal(err)
	}
	got := fake.last()
	// sign 不做 URL 编码，同 Java
	wantQuery := "access_token=" + secretMarker + "&timestamp=1764907506000&sign=" + vector(t, "DINGTALK_SIGN")
	if got.rawQuery != wantQuery || got.path != "/robot/send" || got.method != http.MethodPost || got.host != "oapi.dingtalk.com" {
		t.Errorf("请求 %s %s %s?%s", got.method, got.host, got.path, got.rawQuery)
	}
	content := strings.ReplaceAll(vector(t, "DINGTALK_CONTENT"), `\n`, "\n")
	// Java 的请求体是 HashMap，遍历顺序为 text 在前、msgtype 在后（HutoolProbe 的 HASHMAP_ORDER 实测）
	wantBody := `{"text":{"content":` + json.Quote(content) + `},"msgtype":"text"}`
	if got.body != wantBody {
		t.Errorf("请求体\n得到 %s\n期望 %s", got.body, wantBody)
	}
	if got.header.Get("Content-Type") != "application/json;charset=UTF-8" {
		t.Errorf("Content-Type = %q", got.header.Get("Content-Type"))
	}
	if want := `true "0" nil nil "` + fixedSerialNo + `"`; describeSend(result) != want {
		t.Errorf("结果 %s", describeSend(result))
	}
}

// ========== 各渠道的响应与异常 ==========

func TestAliyunSendAndTemplateBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	client := newTestClient(t, fake, aliyunTime, aliyunProps())
	ctx := context.Background()

	// 响应不是 OK
	fake.handler = respondJSON(400, `{"Code":"isv.BUSINESS_LIMIT_CONTROL","Message":"触发限流","RequestId":"r2"}`)
	result, err := client.SendSms(ctx, 1, "1", "T", nil)
	if err != nil || describeSend(result) != `false "isv.BUSINESS_LIMIT_CONTROL" "触发限流" "r2" nil` {
		t.Errorf("限流：%v %v", result, err)
	}
	if got := fake.last(); !strings.Contains(got.rawQuery, "TemplateParam=%7B%7D") {
		t.Errorf("没有模板参数时应为 {}：%s", got.rawQuery)
	}

	// 重复的参数名：位置取第一次、值取最后一次
	fake.handler = respondJSON(200, `{"Code":"OK"}`)
	if _, err := client.SendSms(ctx, 1, "1", "T", params(t, "a", "1", "b", "2", "a", "3")); err != nil {
		t.Fatal(err)
	}
	if got := fake.last(); !strings.Contains(got.rawQuery, "TemplateParam="+percentCode(`{"a":3,"b":2}`)) {
		t.Errorf("重复参数名：%s", got.rawQuery)
	}

	// 模板状态
	status := func(response string) (*TemplateResult, error) {
		fake.handler = respondJSON(200, response)
		return client.GetSmsTemplate(ctx, "SMS_1")
	}
	for code, want := range map[string]string{"0": "1", "1": "2", "2": "3", `"1"`: "2"} {
		template, err := status(`{"Code":"OK","TemplateCode":"SMS_1","TemplateContent":"内容","TemplateStatus":` + code + `,"Reason":"原因"}`)
		if err != nil || describeTemplate(template) != `"SMS_1" "内容" `+want+` "原因"` {
			t.Errorf("TemplateStatus=%s：%s %v", code, describeTemplate(template), err)
		}
	}
	if got := fake.last(); got.rawQuery != "TemplateCode=SMS_1" || got.header.Get("X-Acs-Action") != "GetSmsTemplate" {
		t.Errorf("模板请求 %s %s", got.rawQuery, got.header.Get("X-Acs-Action"))
	}
	if template, err := status(`{"Code":"isv.TEMPLATE_MISSING","Message":"x"}`); template != nil || err != nil {
		t.Errorf("响应码不是 OK 应返回 nil：%v %v", template, err)
	}
	_, err = status(`{"Code":"OK","TemplateStatus":3}`)
	wantError(t, err, "IllegalArgumentException: 未知审核状态(3)")
	_, err = status(`{"Code":"OK"}`)
	wantError(t, err, "NullPointerException")
	_, err = status(`{"Code":"OK","TemplateStatus":null}`)
	wantError(t, err, "NullPointerException")
	template, err := status(`{"Code":"OK","TemplateStatus":1,"Reason":null}`)
	if err != nil || describeTemplate(template) != `nil nil 2 nil` {
		t.Errorf("缺少字段：%s %v", describeTemplate(template), err)
	}
}

func TestAliyunRequiresSignature(t *testing.T) {
	fake := newFakeChannel(t, nil)
	for _, signature := range []*string{nil, str(""), str("  \t")} {
		props := aliyunProps()
		props.Signature = signature
		client := newTestClient(t, fake, aliyunTime, props)
		_, err := client.SendSms(context.Background(), 1, "1", "T", nil)
		wantError(t, err, "IllegalArgumentException: 短信签名不能为空")
	}
	if fake.count() != 0 {
		t.Fatalf("签名为空时不应发请求，收到 %d 个", fake.count())
	}
}

func TestTencentBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	client := newTestClient(t, fake, tencentTime, tencentProps())
	ctx := context.Background()
	send := func(response string) (*SendResult, error) {
		fake.handler = respondJSON(200, response)
		return client.SendSms(ctx, 1, "13800000000", "100", params(t, "k", "1.0"))
	}

	result, err := send(`{"Response":{"Error":{"Code":"AuthFailure.SignatureFailure","Message":"签名失败"},"RequestId":"r1"}}`)
	if err != nil || describeSend(result) != `false "AuthFailure.SignatureFailure" "签名失败" "r1" nil` {
		t.Errorf("Error：%v %v", result, err)
	}
	if got := fake.last().body; !strings.Contains(got, `"TemplateParamSet":["1.0"]`) {
		t.Errorf("参数值按 String.valueOf：%s", got)
	}
	result, err = send(`{"Response":{"SendStatusSet":[{"Code":"LimitExceeded.PhoneNumberDailyLimit","Message":"超限","SerialNo":""}],"RequestId":"r1"}}`)
	if err != nil || describeSend(result) != `false nil "超限" "r1" ""` {
		t.Errorf("发送失败：%s %v", describeSend(result), err)
	}
	for body, class := range map[string]string{
		`{}`:                                   "NullPointerException",
		`{"Response":null}`:                    "NullPointerException",
		`{"Response":{"RequestId":"r"}}`:       "NullPointerException",
		`{"Response":{"SendStatusSet":[]}}`:    "NullPointerException",
		`{"Response":{"SendStatusSet":"abc"}}`: "JSONException",
		`{"Response":[1]}`:                     "ClassCastException",
	} {
		_, err := send(body)
		wantError(t, err, class)
	}
	// SendStatusSet 里是数字：Hutool 当成空对象，各字段都是 null
	result, err = send(`{"Response":{"SendStatusSet":[1]}}`)
	if err != nil || describeSend(result) != `false nil nil nil nil` {
		t.Errorf("数字元素：%s %v", describeSend(result), err)
	}

	// 没有 SignName 时 Hutool 不写该键
	props := tencentProps()
	props.Signature = nil
	noSign := newTestClient(t, fake, tencentTime, props)
	fake.handler = respondJSON(200, `{"Response":{"SendStatusSet":[{"Code":"Ok"}]}}`)
	if _, err := noSign.SendSms(ctx, 1, "1", "2", nil); err != nil {
		t.Fatal(err)
	}
	if got := fake.last().body; got != `{"PhoneNumberSet":["1"],"SmsSdkAppId":"1400000001","TemplateId":"2","TemplateParamSet":[]}` {
		t.Errorf("无签名的请求体 %s", got)
	}
}

func TestTencentTemplateBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	client := newTestClient(t, fake, tencentTime, tencentProps())
	ctx := context.Background()
	get := func(templateID, response string) (*TemplateResult, error) {
		fake.handler = respondJSON(200, response)
		return client.GetSmsTemplate(ctx, templateID)
	}
	set := func(item string) string {
		return `{"Response":{"DescribeTemplateStatusSet":[` + item + `],"RequestId":"r"}}`
	}
	for code, want := range map[string]string{"1": "1", "0": "2", "-1": "3"} {
		template, err := get("007", set(`{"TemplateContent":"内容","StatusCode":`+code+`,"ReviewReply":"回复"}`))
		if err != nil || describeTemplate(template) != `"007" "内容" `+want+` "回复"` {
			t.Errorf("StatusCode=%s：%s %v", code, describeTemplate(template), err)
		}
	}
	if got := fake.last().body; got != `{"International":0,"TemplateIdSet":[7]}` {
		t.Errorf("Integer.valueOf(\"007\") 应写成 7：%s", got)
	}
	_, err := get("1", set(`{"TemplateContent":"c","StatusCode":2,"ReviewReply":"r"}`))
	wantError(t, err, "IllegalArgumentException: 未知审核状态(2)")
	_, err = get("1", set(`{"StatusCode":0,"ReviewReply":"r"}`))
	wantError(t, err, "NullPointerException")
	_, err = get("1", set(`{"TemplateContent":"c","ReviewReply":"r"}`))
	wantError(t, err, "NullPointerException")
	_, err = get("1", set(`{"TemplateContent":"c","StatusCode":0}`))
	wantError(t, err, "NullPointerException")
	_, err = get("1", set(``))
	wantError(t, err, "NullPointerException")
	_, err = get("1", `{"Response":{"Error":{"Code":"X","Message":"m"},"RequestId":"r"}}`)
	wantError(t, err, "NullPointerException")
	// ReviewReply 为 JSON null 时 toString 是 "null"
	template, err := get("1", set(`{"TemplateContent":"c","StatusCode":0,"ReviewReply":null}`))
	if err != nil || describeTemplate(template) != `"1" "c" 2 "null"` {
		t.Errorf("ReviewReply=null：%s %v", describeTemplate(template), err)
	}

	before := fake.count()
	for input, message := range map[string]string{
		"abc":        `For input string: "abc"`,
		"":           `For input string: ""`,
		" 1":         `For input string: " 1"`,
		"2147483648": `For input string: "2147483648"`,
		"1.5":        `For input string: "1.5"`,
	} {
		_, err := client.GetSmsTemplate(ctx, input)
		wantError(t, err, "NumberFormatException: "+message)
	}
	if fake.count() != before {
		t.Error("模板编号不是整数时不应发请求")
	}
}

func TestHuaweiBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	client := newTestClient(t, fake, aliyunTime, huaweiProps())
	ctx := context.Background()
	send := func(response string) (*SendResult, error) {
		fake.handler = respondJSON(200, response)
		return client.SendSms(ctx, 9, "13800000000", "tpl", nil)
	}
	// 密钥不正确：没有 result
	result, err := send(`{"code":"E000510","description":"Unauthorized"}`)
	if err != nil || describeSend(result) != `false "E000510" "Unauthorized" nil nil` {
		t.Errorf("无 result：%s %v", describeSend(result), err)
	}
	if got := fake.last().body; got != "from=8824000001&to=13800000000&templateId=tpl&templateParas=%5B%5D&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=9" {
		t.Errorf("无参数的请求体 %s", got)
	}
	result, err = send(`{"code":"E200015","description":"x","result":[{"smsMsgId":"m2","status":"E200015"}]}`)
	if err != nil || describeSend(result) != `false "E200015" nil nil "m2"` {
		t.Errorf("code 不是 000000（APICode 取 result[0].status）：%s %v", describeSend(result), err)
	}
	for body, class := range map[string]string{
		`{"code":"000000","result":[]}`:       "NullPointerException",
		`{"code":"000000","result":null}`:     "NullPointerException",
		`{"code":"000000","result":"abc"}`:    "JSONException",
		`{"code":"000000","result":{"a":1}}`:  "ClassCastException",
		`{"code":"000000","result":[[1]]}`:    "ClassCastException",
		`{"code":"000000","result":["{"]}`:    "JSONException",
		`{"code":"000000","result":[null,1]}`: "NullPointerException",
	} {
		_, err := send(body)
		wantError(t, err, class)
	}

	// 回调地址与手机号为空时整段不写（含前面的 &）
	props := huaweiProps()
	props.CallbackURL = nil
	noCallback := newTestClient(t, fake, aliyunTime, props)
	fake.handler = respondJSON(200, `{"code":"000000","result":[{"smsMsgId":"m"}]}`)
	if _, err := noCallback.SendSms(ctx, 9, "", "tpl", nil); err != nil {
		t.Fatal(err)
	}
	if got := fake.last().body; got != "from=8824000001&templateId=tpl&templateParas=%5B%5D&extend=9" {
		t.Errorf("没有手机号与回调地址的请求体 %s", got)
	}

	// 模板查询不联网：只校验「编号 sender」
	before := fake.count()
	template, err := client.GetSmsTemplate(ctx, "tpl8823 sender")
	if err != nil || describeTemplate(template) != `"tpl8823 sender" nil 2 nil` {
		t.Errorf("模板：%s %v", describeTemplate(template), err)
	}
	for _, id := range []string{"tpl", "a b c", "a  b", "", " "} {
		_, err := client.GetSmsTemplate(ctx, id)
		wantError(t, err, "IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender")
	}
	if template, err := client.GetSmsTemplate(ctx, "a b "); err != nil || template == nil {
		t.Errorf("末尾空串被去掉后是两段：%v %v", template, err)
	}
	if fake.count() != before {
		t.Error("华为云查询模板不应发请求")
	}
}

func TestQiniuBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	client := newTestClient(t, fake, aliyunTime, qiniuProps())
	ctx := context.Background()
	send := func(response string) (*SendResult, error) {
		fake.handler = respondJSON(200, response)
		return client.SendSms(ctx, 9, "13800000000", "tpl", params(t, "k", `"v"`))
	}
	result, err := send(`{"error":"BadToken","message":"bad token","request_id":"rid"}`)
	if err != nil || describeSend(result) != `false "BadToken" "bad token" "rid" nil` {
		t.Errorf("失败：%s %v", describeSend(result), err)
	}
	result, err = send(`{"error":"","message_id":"m"}`)
	if err != nil || describeSend(result) != `true nil nil nil "m"` {
		t.Errorf("error 为空串按成功：%s %v", describeSend(result), err)
	}
	result, err = send(`{}`)
	if err != nil || describeSend(result) != `false nil nil nil nil` {
		t.Errorf("没有 message_id：%s %v", describeSend(result), err)
	}
	result, err = send(`{"message_id":null}`)
	if err != nil || describeSend(result) != `true nil nil nil nil` {
		t.Errorf("message_id 为 null 仍算包含：%s %v", describeSend(result), err)
	}

	get := func(response string) (*TemplateResult, error) {
		fake.handler = respondJSON(200, response)
		return client.GetSmsTemplate(ctx, "tpl-1")
	}
	for status, want := range map[string]string{"passed": "2", "reviewing": "1", "rejected": "3"} {
		template, err := get(`{"id":"tpl-1","template":"t","audit_status":"` + status + `","reject_reason":"r"}`)
		if err != nil || describeTemplate(template) != `"tpl-1" "t" `+want+` "r"` {
			t.Errorf("audit_status=%s：%s %v", status, describeTemplate(template), err)
		}
	}
	// Java 的 String.format("未知审核状态(%str)", status) 在状态后多出字面量 "tr"
	_, err = get(`{"audit_status":"weird"}`)
	wantError(t, err, "IllegalArgumentException: 未知审核状态(weirdtr)")
	_, err = get(`{"error":"NotFound","message":"x"}`)
	wantError(t, err, "NullPointerException")
}

func TestDingTalkBranches(t *testing.T) {
	fake := newFakeChannel(t, nil)
	opts := fake.options(tencentTime)
	opts.UUID = func() string { return fixedSerialNo }
	client, err := NewClient(dingTalkProps(), opts)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	send := func(response string) (*SendResult, error) {
		fake.handler = respondJSON(200, response)
		return client.SendSms(ctx, 1, "13800000000", "x", nil)
	}
	for response, want := range map[string]string{
		`{"errcode":310000,"errmsg":"sign not match"}`: `false "310000" nil nil "` + fixedSerialNo + `"`,
		`{"errcode":"0","errorMsg":"ok"}`:              `true "0" "ok" nil "` + fixedSerialNo + `"`,
		`{"errcode":0.0}`:                              `false "0.0" nil nil "` + fixedSerialNo + `"`,
		`{}`:                                           `false nil nil nil "` + fixedSerialNo + `"`,
		``:                                             `false nil nil nil "` + fixedSerialNo + `"`,
		`null`:                                         `false nil nil nil "` + fixedSerialNo + `"`,
		`{"errcode":null}`:                             `false nil nil nil "` + fixedSerialNo + `"`,
	} {
		result, err := send(response)
		if err != nil || describeSend(result) != want {
			t.Errorf("响应 %q：%v %v", response, result, err)
		}
	}
	for _, response := range []string{`[1]`, `not json`, `"x"`, ` `, `<html>` + secretMarker + `</html>`} {
		_, err := send(response)
		if err == nil || err.Error() != errNotJSONText {
			t.Errorf("响应 %q 应报 %q：%v", response, errNotJSONText, err)
		}
	}
	// 内容里的模板参数：重复键只出现一次，值是 Java toString
	fake.handler = respondJSON(200, `{"errcode":0}`)
	if _, err := client.SendSms(ctx, 7, "m", "x", params(t, "a", "1", "b", `{"x":[1,null,"s"]}`, "a", "2.50", "c", "null")); err != nil {
		t.Fatal(err)
	}
	want := `{"text":{"content":"【模拟短信】\n手机号：m\n短信日志编号：7\n模板参数：{a=2.5, b={x=[1, null, s]}, c=null}"},"msgtype":"text"}`
	if got := fake.last().body; got != want {
		t.Errorf("请求体\n得到 %s\n期望 %s", got, want)
	}

	// 模板与回调
	template, err := client.GetSmsTemplate(ctx, "tpl")
	if err != nil || describeTemplate(template) != `"tpl" "" 2 ""` {
		t.Errorf("模板：%s %v", describeTemplate(template), err)
	}
	_, err = client.ParseReceiveStatus("[]")
	wantError(t, err, "UnsupportedOperationException: 模拟短信客户端，暂时无需解析回调")
}

// ========== 传输与响应 ==========

func TestTransportFailuresUseFixedTextWithoutURL(t *testing.T) {
	// 连接被拒：先起服务拿到地址再关掉
	closed := newFakeChannel(t, nil)
	closed.server.Close()
	client := newTestClient(t, closed, tencentTime, dingTalkProps())
	_, err := client.SendSms(context.Background(), 1, "1", "x", nil)
	if err == nil || err.Error() != "连接短信渠道失败" {
		t.Fatalf("连接被拒：%v", err)
	}
	if msg := err.Error(); strings.Contains(msg, secretMarker) || strings.Contains(msg, "127.0.0.1") || strings.Contains(msg, "dial") {
		t.Fatalf("错误里带了地址或底层错误：%s", msg)
	}

	// 超时
	block := make(chan struct{})
	slow := newFakeChannel(t, func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-block:
		case <-r.Context().Done():
		}
	})
	t.Cleanup(func() { close(block) })
	opts := slow.options(tencentTime)
	opts.HTTP = &http.Client{Timeout: 100 * time.Millisecond}
	timeoutClient, err := NewClient(dingTalkProps(), opts)
	if err != nil {
		t.Fatal(err)
	}
	_, err = timeoutClient.SendSms(context.Background(), 1, "1", "x", nil)
	if err == nil || err.Error() != "请求短信渠道超时" {
		t.Fatalf("超时：%v", err)
	}
	var timeout interface{ Timeout() bool }
	if !errors.As(err, &timeout) || !timeout.Timeout() {
		t.Error("超时错误应实现 Timeout()")
	}

	// 调用方取消
	canceled, cancel := context.WithCancel(context.Background())
	cancel()
	_, err = timeoutClient.SendSms(canceled, 1, "1", "x", nil)
	if err == nil || strings.Contains(err.Error(), "127.0.0.1") || strings.Contains(err.Error(), secretMarker) {
		t.Fatalf("取消：%v", err)
	}
}

func TestNonJSONAndNonSuccessStatusResponses(t *testing.T) {
	fake := newFakeChannel(t, nil)
	cases := map[string]ChannelProperties{
		"阿里云": aliyunProps(), "腾讯云": tencentProps(), "华为云": huaweiProps(), "七牛云": qiniuProps(), "钉钉": dingTalkProps(),
	}
	for name, props := range cases {
		client := newTestClient(t, fake, tencentTime, props)
		// 网关错误页回显请求参数：不能出现在错误里
		fake.handler = respondJSON(502, "<html>Bad Gateway "+secretMarker+"</html>")
		_, err := client.SendSms(context.Background(), 1, "13800000000", "tpl", nil)
		if err == nil || err.Error() != errNotJSONText {
			t.Errorf("%s：HTML 响应应报 %q：%v", name, errNotJSONText, err)
		}
		// 空响应体
		fake.handler = respondJSON(200, "")
		if props.Code != enums.SmsChannelDebugDingTalk {
			if _, err := client.SendSms(context.Background(), 1, "13800000000", "tpl", nil); err == nil || err.Error() != errNotJSONText {
				t.Errorf("%s：空响应体应报 %q：%v", name, errNotJSONText, err)
			}
		}
	}

	// 非 2xx 但是 JSON：与 Hutool 一样照常解析
	aliyun := newTestClient(t, fake, aliyunTime, aliyunProps())
	fake.handler = respondJSON(500, `{"Code":"isp.RAM_PERMISSION_DENY","Message":"denied"}`)
	result, err := aliyun.SendSms(context.Background(), 1, "1", "T", nil)
	if err != nil || describeSend(result) != `false "isp.RAM_PERMISSION_DENY" "denied" nil nil` {
		t.Errorf("500 + JSON：%v %v", result, err)
	}
}

func TestRedirectsAreNotFollowed(t *testing.T) {
	var hits int
	var mu sync.Mutex
	fake := newFakeChannel(t, func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		hits++
		mu.Unlock()
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	})
	client := newTestClient(t, fake, aliyunTime, aliyunProps())
	_, err := client.SendSms(context.Background(), 1, "1", "T", nil)
	if err == nil || err.Error() != errNotJSONText {
		t.Fatalf("302 的响应体不是 JSON：%v", err)
	}
	if hits != 1 {
		t.Fatalf("跟随了重定向，共 %d 次请求", hits)
	}
}

func TestOversizedResponseIsRejected(t *testing.T) {
	fake := newFakeChannel(t, func(w http.ResponseWriter, _ *http.Request) {
		chunk := strings.Repeat("a", 1<<20)
		for i := 0; i < 9; i++ {
			_, _ = io.WriteString(w, chunk)
		}
	})
	client := newTestClient(t, fake, aliyunTime, aliyunProps())
	_, err := client.SendSms(context.Background(), 1, "1", "T", nil)
	if err == nil || err.Error() != "读取短信渠道响应失败" {
		t.Fatalf("超大响应：%v", err)
	}
}

func TestNewHTTPClientSettings(t *testing.T) {
	client := NewHTTPClient()
	if client.Timeout != 30*time.Second {
		t.Errorf("整体超时 %v", client.Timeout)
	}
	if err := client.CheckRedirect(nil, nil); !errors.Is(err, http.ErrUseLastResponse) {
		t.Errorf("应不跟随重定向：%v", err)
	}
	transport, ok := client.Transport.(*http.Transport)
	if !ok || transport.DialContext == nil || transport.TLSHandshakeTimeout != 10*time.Second {
		t.Errorf("传输配置 %#v", client.Transport)
	}
}

// ========== NewClient ==========

func TestNewClientAssertions(t *testing.T) {
	with := func(code string, key, secret *string) ChannelProperties {
		return ChannelProperties{Code: code, APIKey: key, APISecret: secret}
	}
	cases := []struct {
		name  string
		props ChannelProperties
		want  string
	}{
		{"未知渠道", with("OTHER", str("k"), str("s")), "IllegalArgumentException: 渠道类型(null) 为空"},
		{"空渠道编码", with("", str("k"), str("s")), "IllegalArgumentException: 渠道类型(null) 为空"},
		{"小写编码", with("aliyun", str("k"), str("s")), "IllegalArgumentException: 渠道类型(null) 为空"},
		{"阿里云无 key", with(enums.SmsChannelAliyun, nil, str("s")), "IllegalArgumentException: apiKey 不能为空"},
		{"阿里云空 key", with(enums.SmsChannelAliyun, str(""), str("s")), "IllegalArgumentException: apiKey 不能为空"},
		{"阿里云无 secret", with(enums.SmsChannelAliyun, str("k"), nil), "IllegalArgumentException: apiSecret 不能为空"},
		{"阿里云都没有时先报 key", with(enums.SmsChannelAliyun, nil, nil), "IllegalArgumentException: apiKey 不能为空"},
		{"七牛空 secret", with(enums.SmsChannelQiniu, str("k"), str("")), "IllegalArgumentException: apiSecret 不能为空"},
		{"钉钉无 key", with(enums.SmsChannelDebugDingTalk, nil, str("s")), "IllegalArgumentException: apiKey 不能为空"},
		{"腾讯云都没有时先报 secret", with(enums.SmsChannelTencent, nil, nil), "IllegalArgumentException: apiSecret 不能为空"},
		{"腾讯云无 key", with(enums.SmsChannelTencent, nil, str("s")), "IllegalArgumentException: apiKey 不能为空"},
		{"腾讯云一段", with(enums.SmsChannelTencent, str("id"), str("s")), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"},
		{"腾讯云三段", with(enums.SmsChannelTencent, str("a b c"), str("s")), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"},
		{"腾讯云连续空格", with(enums.SmsChannelTencent, str("a  b"), str("s")), "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]"},
		{"华为云无 key", with(enums.SmsChannelHuawei, nil, str("s")), "IllegalArgumentException: apiKey 不能为空"},
		{"华为云无 secret", with(enums.SmsChannelHuawei, str("a b"), nil), "IllegalArgumentException: apiSecret 不能为空"},
		{"华为云一段", with(enums.SmsChannelHuawei, str("ak"), str("s")), "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]"},
		{"华为云三段", with(enums.SmsChannelHuawei, str("a b c"), str("s")), "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]"},
	}
	for _, c := range cases {
		client, err := NewClient(c.props, ClientOptions{})
		if client != nil {
			t.Errorf("%s：不应创建客户端", c.name)
		}
		if err == nil || errorClass(err) != c.want {
			t.Errorf("%s：得到 %v，期望 %s", c.name, err, c.want)
		}
	}
	for _, code := range []string{enums.SmsChannelAliyun, enums.SmsChannelQiniu, enums.SmsChannelDebugDingTalk} {
		if client, err := NewClient(with(code, str("k"), str("s")), ClientOptions{}); err != nil || client == nil {
			t.Errorf("%s：%v", code, err)
		}
	}
}

func TestCombinedKeySplitsOnLastSpaceOfRawValue(t *testing.T) {
	cases := []struct {
		key, first, second string
	}{
		{"id app", "id", "app"},
		{" id app", " id", "app"},
		{"id app ", "id app", ""},
	}
	for _, c := range cases {
		props := ChannelProperties{Code: enums.SmsChannelTencent, APIKey: str(c.key), APISecret: str("s")}
		client, err := NewClient(props, ClientOptions{})
		if err != nil {
			t.Fatalf("%q：%v", c.key, err)
		}
		tencent := client.(*tencentClient)
		if tencent.secretID != c.first || tencent.sdkAppID != c.second {
			t.Errorf("腾讯云 %q 拆成 %q、%q", c.key, tencent.secretID, tencent.sdkAppID)
		}
		props.Code = enums.SmsChannelHuawei
		client, err = NewClient(props, ClientOptions{})
		if err != nil {
			t.Fatalf("%q：%v", c.key, err)
		}
		huawei := client.(*huaweiClient)
		if huawei.accessKey != c.first || huawei.sender != c.second {
			t.Errorf("华为云 %q 拆成 %q、%q", c.key, huawei.accessKey, huawei.sender)
		}
	}
}

func TestNewClientDefaults(t *testing.T) {
	client, err := NewClient(aliyunProps(), ClientOptions{})
	if err != nil {
		t.Fatal(err)
	}
	base := client.(*aliyunClient).baseClient
	if base.httpClient == nil || base.location != time.Local || base.now == nil || base.uuid == nil || base.rewrite != nil {
		t.Fatalf("默认值 %#v", base)
	}
	first, second := base.uuid(), base.uuid()
	if first == second || len(first) != 36 || first[14] != '4' || strings.Count(first, "-") != 4 {
		t.Errorf("UUID 格式 %s %s", first, second)
	}
	if time.Since(base.now()) > time.Minute {
		t.Error("Now 默认应取当前时间")
	}
}

// ========== 回调 ==========

func parseReceive(t *testing.T, client Client, text string) []string {
	t.Helper()
	results, err := client.ParseReceiveStatus(text)
	if err != nil {
		t.Fatalf("解析 %q：%v", text, err)
	}
	if results == nil {
		t.Fatalf("解析 %q 得到 nil 切片", text)
	}
	lines := make([]string, len(results))
	for i, result := range results {
		lines[i] = describeReceive(result)
	}
	return lines
}

func TestAliyunReceiveStatus(t *testing.T) {
	client := newTestClient(t, newFakeChannel(t, nil), aliyunTime, aliyunProps())
	got := parseReceive(t, client, `[{"send_time":"2026-12-05 04:05:06","report_time":"2026-12-05 04:05:08","success":true,"err_msg":"用户接收成功","err_code":"DELIVERED","phone_number":"15601691300","sms_size":"1","biz_id":"b1","out_id":"1024"},`+
		`{"report_time":"2026-12-05T04:05:09","success":"false","err_code":"MOBILE_NOT_ON_SERVICE","phone_number":"2","biz_id":"b2","out_id":9007199254740993},`+
		`{"report_time":"bad","success":"yes","out_id":"x"},{"success":null,"out_id":null},{}, null]`)
	want := []string{
		`true "DELIVERED" "用户接收成功" "15601691300" 2026-12-05T04:05:08@Asia/Shanghai "b1" 1024`,
		`false "MOBILE_NOT_ON_SERVICE" nil "2" 2026-12-05T04:05:09@Asia/Shanghai "b2" 9007199254740993`,
		`true nil nil nil nil nil nil`,
		`nil nil nil nil nil nil nil`,
		`nil nil nil nil nil nil nil`,
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Errorf("得到\n%s\n期望\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	if empty := parseReceive(t, client, `[]`); len(empty) != 0 {
		t.Errorf("空数组：%v", empty)
	}
	for text, class := range map[string]string{
		``: "JSONException", `{}`: "JSONException", `abc`: "JSONException", `[`: "JSONException", `null`: "JSONException",
		`[1]`: "ClassCastException", `["x"]`: "ClassCastException", `[[]]`: "ClassCastException",
	} {
		_, err := client.ParseReceiveStatus(text)
		wantError(t, err, class)
	}
}

func TestTencentReceiveStatus(t *testing.T) {
	client := newTestClient(t, newFakeChannel(t, nil), tencentTime, tencentProps())
	got := parseReceive(t, client, `[{"user_receive_time":"2026-12-05 04:05:08","nationcode":"86","mobile":"15601691300","report_status":"SUCCESS","errmsg":"DELIVRD","description":"用户短信送达成功","sid":"s1"},`+
		`{"user_receive_time":"2026-12-05 04:05:09","mobile":"2","report_status":"FAIL","errmsg":"MK:0001","description":"失败","sid":"s2"},{}]`)
	want := []string{
		`true "DELIVRD" "用户短信送达成功" "15601691300" 2026-12-05T04:05:08@Asia/Shanghai "s1" nil`,
		`false "MK:0001" "失败" "2" 2026-12-05T04:05:09@Asia/Shanghai "s2" nil`,
		`false nil nil nil nil nil nil`,
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Errorf("得到\n%s\n期望\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	for _, text := range []string{``, `{"a":1}`, `not json`, `[1]`} {
		if _, err := client.ParseReceiveStatus(text); err == nil {
			t.Errorf("%q 应解析失败", text)
		}
	}
}

func TestHuaweiReceiveStatus(t *testing.T) {
	client := newTestClient(t, newFakeChannel(t, nil), aliyunTime, huaweiProps())
	got := parseReceive(t, client, `status=DELIVRD&statusDesc=ok&to=%2B8615601691300&smsMsgId=m1&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024`)
	want := `true "DELIVRD" "ok" "+8615601691300" 2026-12-05T04:05:06@Asia/Shanghai "m1" 1024`
	if len(got) != 1 || got[0] != want {
		t.Errorf("得到 %v\n期望 %s", got, want)
	}
	// 带偏移的时间换成 UTC 墙上时间；状态不是 DELIVRD 时 Success 为 false（不是 nil）
	got = parseReceive(t, client, `status=UNDELIV&updateTime=2026-12-05T12%3A05%3A06%2B08%3A00&extend=-5`)
	if want := `false "UNDELIV" nil nil 2026-12-05T04:05:06@Asia/Shanghai nil -5`; len(got) != 1 || got[0] != want {
		t.Errorf("得到 %v\n期望 %s", got, want)
	}
	for text, want := range map[string]string{
		`status=DELIVRD&extend=1`:                                        "NullPointerException: text",
		`status=DELIVRD&updateTime=2026-12-05T04%3A05%3A06Z`:             "NumberFormatException: Cannot parse null string",
		`updateTime=2026-12-05T04%3A05%3A06Z&extend=abc`:                 `NumberFormatException: For input string: "abc"`,
		`updateTime=2026-12-05T04%3A05%3A06Z&extend=9223372036854775808`: `NumberFormatException: For input string: "9223372036854775808"`,
		`updateTime=2026-12-05+04%3A05%3A06Z&extend=1`:                   "DateTimeParseException",
		`updateTime=2026-12-05T04%3A05%3A06&extend=1`:                    "DateTimeParseException",
		`updateTime=&extend=1`:                                           "DateTimeParseException",
		``:                                                               "NullPointerException: text",
		`updateTime=2026-12-05T04:05:06Z&updateTime=bad&extend=1`:        "DateTimeParseException",
		`updateTime=2026-12-05T04:05:06Z&extend=1&extend=2x`:             "NumberFormatException",
		`https://example.com/cb`:                                         "NullPointerException: text",
	} {
		_, err := client.ParseReceiveStatus(text)
		wantError(t, err, want)
	}
	// 最后一个同名参数生效
	got = parseReceive(t, client, `updateTime=bad&updateTime=2026-12-05T04:05:06Z&extend=1&extend=2`)
	if want := `false nil nil nil 2026-12-05T04:05:06@Asia/Shanghai nil 2`; len(got) != 1 || got[0] != want {
		t.Errorf("重复参数：%v", got)
	}
}

func TestQiniuReceiveStatus(t *testing.T) {
	client := newTestClient(t, newFakeChannel(t, nil), aliyunTime, qiniuProps())
	got := parseReceive(t, client, `{"items":[{"status":"DELIVRD","mobile":"15601691300","delivrd_at":1764907508,"message_id":"m1","seq":"1024","extra":1},`+
		`{"status":"REJECTD","mobile":"2","delivrd_at":"1764907509","message_id":"m2","seq":7}]}`)
	want := []string{
		`true nil "DELIVRD" "15601691300" 2025-12-05T12:05:08@Asia/Shanghai "m1" 1024`,
		`false nil "REJECTD" "2" 2025-12-05T12:05:09@Asia/Shanghai "m2" 7`,
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Errorf("得到\n%s\n期望\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	// 没有 items 与 items 为空：convertList 返回空列表
	for _, text := range []string{`{}`, `{"items":null}`, `{"items":[]}`} {
		if got := parseReceive(t, client, text); len(got) != 0 {
			t.Errorf("%s：%v", text, got)
		}
	}
	for text, class := range map[string]string{
		``: "JSONException", `[]`: "JSONException", `abc`: "JSONException",
		`{"items":5}`: "JSONException", `{"items":{"a":1}}`: "ClassCastException", `{"items":"abc"}`: "JSONException",
		`{"items":[1]}`:                    "ClassCastException",
		`{"items":[null]}`:                 "ClassCastException",
		`{"items":[{"status":"DELIVRD"}]}`: "NullPointerException",
		`{"items":[{"delivrd_at":"x"}]}`:   "NullPointerException",
		`{"items":[{"delivrd_at":1e30}]}`:  "",
		`{"items":[{"delivrd_at":9e18}]}`:  "DateTimeException",
	} {
		_, err := client.ParseReceiveStatus(text)
		if class == "" {
			continue
		}
		wantError(t, err, class)
	}
	// items 是 JSON 数组文本时按数组解析（Hutool getJSONArray 的行为）
	if got := parseReceive(t, client, `{"items":"[{\"status\":\"DELIVRD\",\"delivrd_at\":1764907508}]"}`); len(got) != 1 {
		t.Errorf("items 为文本：%v", got)
	}
}
