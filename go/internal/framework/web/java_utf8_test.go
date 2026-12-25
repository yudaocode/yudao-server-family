package web

import "testing"

// TestJavaUTF8 非法序列的替换个数与 JDK 17 的 new String(bytes, UTF_8) 相同（期望值为实跑结果）。
func TestJavaUTF8(t *testing.T) {
	for input, want := range map[string]string{
		"a中😀":              "a中😀",
		"\xE4\xB8a":        "\uFFFDa",
		"\xED\xA0\x80a":    "\uFFFDa",
		"\xED\xA0a":        "\uFFFDa",
		"\xED\xBF":         "\uFFFD",
		"\xE0\x80\x80":     "\uFFFD\uFFFD\uFFFD",
		"\xF4\x90\x80\x80": "\uFFFD\uFFFD\uFFFD\uFFFD",
		"\xC0\x80":         "\uFFFD\uFFFD",
	} {
		if got := JavaUTF8([]byte(input)); got != want {
			t.Errorf("%x = %q，应为 %q", input, got, want)
		}
	}
}
