package web

import (
	"testing"
	"time"
)

// TestParseISODateTimeMatchesJava TimestampLocalDateTimeDeserializer 的 ISO 分支（ISO_DATE_TIME.parseBest），e2e
// BindingTest.test_expire_time 的写法（Java 9be291b8 实跑）：无秒偏移、区域名（区分大小写）、Z 不区分大小写、
// 小写 t 分隔；偏移格式不对、超出 ±18:00、区域名大小写不对都失败。
func TestParseISODateTimeMatchesJava(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Skip("没有 Asia/Shanghai 时区数据")
	}
	want := time.Date(2099, 1, 1, 10, 20, 30, 0, shanghai) // 02:20:30Z
	for text, expect := range map[string]time.Time{
		"2099-01-01T10:20":                        time.Date(2099, 1, 1, 10, 20, 0, 0, shanghai),
		"2099-01-01T10:20+08:00":                  want.Add(-30 * time.Second),
		"2099-01-01T02:20Z":                       want.Add(-30 * time.Second),
		"2099-01-01T02:20:30z":                    want,
		"2099-01-01T07:50:30+05:30[Asia/Kolkata]": want,
		"2099-01-01t11:20:30+09:00[Asia/Tokyo]":   want,
		"2099-01-01T02:20:30.5Z":                  want.Add(500 * time.Millisecond),
		"2099-01-01T08:20:30-18:00":               want.Add(24 * time.Hour),
		"2099-01-01T10:20:30+08:00:00":            want,
	} {
		got, err := parseISODateTime(text, shanghai)
		if err != nil || !got.Equal(expect) || got.Location() != shanghai {
			t.Errorf("%s = %v %v, want %v", text, got, err, expect)
		}
	}
	for _, bad := range []string{
		"2099-01-01T10:20+08", "2099-01-01T10:20+0800", "2099-01-01T02:20:30z[utc]", "2099-01-01T02:20:30Z[Asia/tokyo]",
		"2099-01-01T10:20[Asia/Tokyo]", "2099-01-01T10:20+18:01", "2099-01-01T10:20+08:60", "2099-02-30T10:20Z",
		"2099-01-01 10:20:30+08:00[Asia/Tokyo]", "2099-01-01T24:00Z", "2099-01-01T10:20+08:00[]",
	} {
		if got, err := parseISODateTime(bad, shanghai); err == nil {
			t.Errorf("%s 应失败，得到 %v", bad, got)
		}
	}
}
