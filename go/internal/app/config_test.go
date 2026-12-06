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
