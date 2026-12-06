package db

import (
	"strings"
	"testing"
)

func TestAutoID(t *testing.T) {
	for _, c := range []struct {
		in   *int64
		want int64
	}{{nil, 0}, {ptr64(0), 0}, {ptr64(7), 7}, {ptr64(-5), -5}} {
		if got := AutoID(c.in); got != c.want {
			t.Errorf("AutoID(%v)=%d，期望 %d", c.in, got, c.want)
		}
	}
}

// 负数编号的错误文本同 MyBatis 3.5.19 + Connector/J 9.7.0 实跑的根因（生成键按无符号取值，不含千分位）。
func TestCheckGeneratedKey(t *testing.T) {
	for _, id := range []int64{0, 1, 7777} {
		if err := CheckGeneratedKey(id); err != nil {
			t.Errorf("CheckGeneratedKey(%d)=%v", id, err)
		}
	}
	err := CheckGeneratedKey(-5)
	if err == nil || !strings.Contains(err.Error(), "Value '18446744073709551611' is outside of valid range for type java.lang.Long") {
		t.Fatalf("CheckGeneratedKey(-5)=%v", err)
	}
}

func ptr64(v int64) *int64 { return &v }
