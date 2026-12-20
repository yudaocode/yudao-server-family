package web

import (
	"reflect"
	"testing"
	"time"
)

// TestAssignDateTimeHutoolBlank TimestampLocalDateTimeDeserializer 先按 StrUtil.isBlank 判空：U+FEFF、U+00A0、U+3164
// 这类 hutool 空白读成 null（之后 @NotNull 报 400），不能进日期解析报系统异常（e2e test_expire_time）。
func TestAssignDateTimeHutoolBlank(t *testing.T) {
	for _, blank := range []string{"\u3000", " \t", "\ufeff", "\u00a0\u3164"} {
		parsed := time.Now()
		holder := &parsed
		field := reflect.ValueOf(&holder).Elem()
		if err := assignDateTime(field, blank, "expireTime"); err != nil {
			t.Fatalf("%q: %v", blank, err)
		}
		if !field.IsNil() {
			t.Fatalf("%q 应读成 null", blank)
		}
	}
	var holder *time.Time
	if err := assignDateTime(reflect.ValueOf(&holder).Elem(), " 2099-01-01 10:20:00\t", "expireTime"); err != nil || holder == nil {
		t.Fatalf("首尾 ASCII 空白应去掉: %v", err)
	}
}
