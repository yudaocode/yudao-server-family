package apilog

import "testing"

// TestJavaDoubleStringKnownDifference 记录与 JDK 17 Double#toString 已知不同的值（go/AGENTS.md 第 13 节）：Go 输出能还原
// 该 double 的最短十进制，JDK 17 的 FloatingDecimal 对这些值不是最短。Java 侧的值来自 ApiLogProbe 实跑（probe_test.go
// 的 TestSanitizeJSONMatchesJackson 里同一条用例被跳过）。这里断言 Go 的现状，实现改动时会提醒同步差异说明。
func TestJavaDoubleStringKnownDifference(t *testing.T) {
	cases := []struct {
		value      float64
		goWant     string
		javaActual string
	}{
		{1e23, "1.0E23", "9.999999999999999E22"},
	}
	for _, item := range cases {
		if got := JavaDoubleString(item.value); got != item.goWant {
			t.Errorf("%v: got %s want %s（Java 为 %s）", item.value, got, item.goWant, item.javaActual)
		}
	}
	got := SanitizeJSON([]byte(`{"n":1e23}`), nil)
	if got == nil || *got != `{"n":1.0E23}` {
		t.Errorf("SanitizeJSON 1e23: %v", got)
	}
}
