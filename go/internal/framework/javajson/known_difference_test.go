package javajson

import "testing"

// TestDoubleStringKnownDifference 记录与 JDK 17 Double#toString 已知不同的值（go/AGENTS.md 第 13 节）：Go 输出能还原
// 该 double 的最短十进制，JDK 17 的 FloatingDecimal 对这些值不是最短。Java 侧的值来自 ApiLogProbe、NotifyProbe 实跑
// （framework/apilog/probe_test.go 与 system/notify/probe_test.go 里的同一条用例在比对时跳过）。这里断言 Go 的现状，实现改动时会提醒同步差异说明。
func TestDoubleStringKnownDifference(t *testing.T) {
	cases := []struct {
		value      float64
		goWant     string
		javaActual string
	}{
		{1e23, "1.0E23", "9.999999999999999E22"},
	}
	for _, item := range cases {
		if got := DoubleString(item.value); got != item.goWant {
			t.Errorf("%v: got %s want %s（Java 为 %s）", item.value, got, item.goWant, item.javaActual)
		}
	}
}
