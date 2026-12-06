package app

import (
	"strings"
	"testing"
)

func TestLoadConfigSmsCode(t *testing.T) {
	t.Setenv(envDatabaseURL, "mysql://u:p@127.0.0.1:1/db")
	t.Setenv(envRedisURL, "redis://127.0.0.1:1/0")
	for _, item := range []struct {
		begin, end string
		want       [2]int
		err        string
	}{
		{"", "", [2]int{100000, 999999}, ""},
		{"9999", "9999", [2]int{9999, 9999}, ""},
		{"0", "", [2]int{0, 999999}, ""},
		{"-1", "", [2]int{}, envSmsCodeBegin + " 只能是非负整数"},
		{"", "x", [2]int{}, envSmsCodeEnd + " 只能是非负整数"},
		{"10", "9", [2]int{}, envSmsCodeBegin + " 不能大于 " + envSmsCodeEnd},
	} {
		t.Setenv(envSmsCodeBegin, item.begin)
		t.Setenv(envSmsCodeEnd, item.end)
		config, err := LoadConfig()
		if item.err != "" {
			if err == nil || !strings.Contains(err.Error(), item.err) {
				t.Fatalf("%q %q：%v", item.begin, item.end, err)
			}
			continue
		}
		if err != nil {
			t.Fatalf("%q %q：%v", item.begin, item.end, err)
		}
		if got := [2]int{config.SmsCode.BeginCode, config.SmsCode.EndCode}; got != item.want {
			t.Fatalf("%q %q：%v", item.begin, item.end, got)
		}
	}
}

// 社交平台的测试地址只接受 http://127.0.0.1:端口。
func TestLoadConfigSocialAPIBaseOverride(t *testing.T) {
	t.Setenv(envDatabaseURL, "mysql://u:p@127.0.0.1:1/db")
	t.Setenv(envRedisURL, "redis://127.0.0.1:1/0")
	for value, want := range map[string]string{
		"":                       "",
		"http://127.0.0.1:8080":  "http://127.0.0.1:8080",
		"http://127.0.0.1:8080/": "http://127.0.0.1:8080",
	} {
		t.Setenv(envSocialAPIBase, value)
		config, err := LoadConfig()
		if err != nil {
			t.Errorf("%q：%v", value, err)
		} else if config.SocialAPIBaseOverride != want {
			t.Errorf("%q：%q", value, config.SocialAPIBaseOverride)
		}
	}
	for _, value := range []string{
		"https://127.0.0.1:8080", "http://localhost:8080", "http://10.0.0.1:80", "http://127.0.0.1",
		"http://127.0.0.1:0", "http://127.0.0.1:8080/x", "http://u:p@127.0.0.1:8080", "http://127.0.0.1:8080?a=1",
		"http://127.0.0.1.example.com:80", "127.0.0.1:8080",
	} {
		t.Setenv(envSocialAPIBase, value)
		if _, err := LoadConfig(); err == nil || !strings.Contains(err.Error(), envSocialAPIBase) {
			t.Errorf("%q 应拒绝：%v", value, err)
		}
	}
}
