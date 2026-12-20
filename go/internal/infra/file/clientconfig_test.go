package file

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/web"
)

func decodeMap(t *testing.T, text string) map[string]any {
	t.Helper()
	decoder := json.NewDecoder(strings.NewReader(text))
	decoder.UseNumber()
	var raw map[string]any
	if err := decoder.Decode(&raw); err != nil {
		t.Fatal(err)
	}
	return raw
}

// TestReadStoredConfigBlank AbstractJsonTypeHandler：Character.isWhitespace 组成的文本读成 null；不换行空格不算空白，解析失败。
func TestReadStoredConfigBlank(t *testing.T) {
	for _, text := range []string{"", " ", "\t\n", "\u3000\u2003"} {
		config, err := readStoredConfig(text)
		if err != nil || config != nil {
			t.Errorf("readStoredConfig(%q) = %v, %v，应读成 null", text, config, err)
		}
	}
	if _, err := readStoredConfig("\u00a0"); err == nil {
		t.Error("不换行空格应按非空白解析并失败")
	}
	config, err := readStoredConfig(`{"@class":"` + classPrefix + `db.DBFileClientConfig","domain":"http://a"}`)
	if err != nil || config == nil || config.Storage() != 1 {
		t.Errorf("正常配置应能读出：%v, %v", config, err)
	}
}

// TestParseClientConfigViolations 各配置类的校验文案（单条违规时与 Java 一致；多条时按字段声明顺序取第一条）。
func TestParseClientConfigViolations(t *testing.T) {
	cases := []struct {
		storage int
		config  string
		want    string
	}{
		{1, `{}`, "domain 不能为空"},
		{1, `{"domain":""}`, "domain 不能为空"},
		{1, `{"domain":"127.0.0.1:48080"}`, "domain 必须是 URL 格式"},
		{1, `{"domain":"http://127.0.0.1:48080"}`, ""},
		{10, `{"domain":"http://a"}`, "基础路径不能为空"},
		{10, `{"basePath":"/tmp","domain":"http://a"}`, ""},
		{11, `{"basePath":"/","domain":"http://a","host":"h","username":"u","password":"p","mode":"Passive"}`, "port 不能为空"},
		{11, `{"basePath":"/","domain":"http://a","host":"h","port":21,"username":"u","password":"p"}`, "连接模式不能为空"},
		{12, `{"basePath":"/","domain":"http://a","host":"h","port":22,"username":"u"}`, "密码不能为空"},
		{12, `{"basePath":"/","domain":"http://a","host":"","port":22,"username":"u","password":"p"}`, "host 不能为空"},
		{20, `{"bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}`, "endpoint 不能为空"},
		{20, `{"endpoint":"","bucket":"","accessKey":"","accessSecret":"","enablePathStyleAccess":false,"enablePublicAccess":true}`, ""},
		{20, `{"endpoint":"e","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false}`, "是否公开访问不能为空"},
		{20, `{"endpoint":"s3.qiniucs.com","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}`, "domain 不能为空"},
		{20, `{"endpoint":"e","domain":"x","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":false,"enablePublicAccess":true}`, "domain 必须是 URL 格式"},
	}
	for _, c := range cases {
		_, err := parseClientConfig(c.storage, decodeMap(t, c.config))
		got := ""
		var service *exception.ServiceError
		if errors.As(err, &service) {
			got = strings.TrimPrefix(service.Msg, "请求参数不正确:")
		} else if err != nil {
			t.Fatalf("%d %s: %v", c.storage, c.config, err)
		}
		if got != c.want {
			t.Errorf("%d %s = %q, want %q", c.storage, c.config, got, c.want)
		}
	}
	if _, err := parseClientConfig(2, map[string]any{}); !errors.Is(err, errUnknownStorage) {
		t.Errorf("未知存储器应按系统异常，得到 %v", err)
	}
}

func TestClientConfigJSON(t *testing.T) {
	config, err := parseClientConfig(10, decodeMap(t, `{"domain":"http://a<b>","basePath":"/t","@class":"x","extra":1}`))
	if err != nil {
		t.Fatal(err)
	}
	body, err := web.Marshal(struct {
		Config ClientConfig `json:"config"`
	}{config})
	if err != nil {
		t.Fatal(err)
	}
	want := `{"config":{"@class":"cn.iocoder.yudao.module.infra.framework.file.core.client.local.LocalFileClientConfig",` +
		`"basePath":"/t","domain":"http://a<b>"}}`
	if string(body) != want {
		t.Errorf("got %s\nwant %s", body, want)
	}
}

func TestGenerateUploadPath(t *testing.T) {
	today := time.Now().In(web.TimeZone()).Format("20060102")
	cases := []struct{ name, directory, want string }{
		{"a.png", "", today + "/a.png"},
		{"a.png", "avatar", "avatar/" + today + "/a.png"},
		{"a.png", "editor-default-image/x", "editor-default-image/x/" + today + "/a.png"},
		{"", "", "INVALID"},
		{"a/b.png", "", "INVALID"},
		{"a.png", "/abs", "INVALID"},
		{"a.png", "a/../b", "INVALID"},
		{"a.png", "a/", "INVALID"},
		{"..", "", "INVALID"},
	}
	for _, c := range cases {
		got, err := generateUploadPath(c.name, c.directory)
		if err != nil {
			got = "INVALID"
		}
		if got != c.want {
			t.Errorf("generateUploadPath(%q, %q) = %q, want %q", c.name, c.directory, got, c.want)
		}
	}
}
