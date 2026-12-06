package apilog

import "testing"

// TestSanitizeJSONDoubleKnownDifference 请求体里 1e23 这类 JDK 17 Double#toString 不是最短表示的值，Go 输出最短十进制
// （与 Java 不同，见 go/AGENTS.md 第 13 节与 javajson 的 TestDoubleStringKnownDifference）。
func TestSanitizeJSONDoubleKnownDifference(t *testing.T) {
	got := SanitizeJSON([]byte(`{"n":1e23}`), nil)
	if got == nil || *got != `{"n":1.0E23}` {
		t.Errorf("SanitizeJSON 1e23: %v", got)
	}
}
