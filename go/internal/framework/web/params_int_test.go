package web

import "testing"

// TestRequiredAndDefaultInt `@RequestParam Integer`：缺失、空串与只有空白、类型错误；带 defaultValue 时的期望来自
// Spring 6.2.19 实跑（output/go/spring-default-int-repeated.1LMqTA/result.log）。
func TestRequiredAndDefaultInt(t *testing.T) {
	mismatch := func(source, detail string) string {
		return "请求参数类型错误:Method parameter 'size': Failed to convert value of type '" + source +
			"' to required type 'java.lang.Integer'; " + detail
	}
	cases := []struct {
		query         string
		required      string // 期望值或错误文案
		defaultResult string
	}{
		{"", "请求参数缺失:size", "10"},
		{"size=", "请求参数缺失:size", "10"},
		{"size=+", "请求参数缺失:size", "10"},
		{"size=%09", "请求参数缺失:size", "10"},
		{"size=0x10", "16", "16"},
		{"size=%201%20", "1", "1"},
		{"size=-3", "-3", "-3"},
		{"size=abc", mismatch("java.lang.String", `For input string: "abc"`), mismatch("java.lang.String", `For input string: "abc"`)},
		{"size=2147483648", mismatch("java.lang.String", `For input string: "2147483648"`), mismatch("java.lang.String", `For input string: "2147483648"`)},
		{"size=&size=5", "请求参数缺失:size", "10"},
		{"size=&size=abc", "请求参数缺失:size", "10"},
		{"size=2&size=abc", "2", "2"},
		{"size=x&size=5", mismatch("java.lang.String[]", `For input string: "x,5"`), mismatch("java.lang.String[]", `For input string: "x,5"`)},
		{"size=+&size=5", "请求参数缺失:size", mismatch("java.lang.String[]", `For input string: ",5"`)},
		{"size=%09&size=5", "请求参数缺失:size", mismatch("java.lang.String[]", `For input string: ",5"`)},
		{"size=+&size=+", "请求参数缺失:size", mismatch("java.lang.String[]", `For input string: ","`)},
		{"size=+&size=abc", "请求参数缺失:size", mismatch("java.lang.String[]", `For input string: ",abc"`)},
	}
	for _, item := range cases {
		params := ParamsFromQuery(item.query)
		got := ""
		if value, err := params.RequiredInt("size"); err != nil {
			got = serviceMessage(err)
		} else {
			got = itoa(value)
		}
		if got != item.required {
			t.Errorf("RequiredInt %q = %s, want %s", item.query, got, item.required)
		}
		got = ""
		if value, err := params.DefaultInt("size", 10); err != nil {
			got = serviceMessage(err)
		} else {
			got = itoa(value)
		}
		if got != item.defaultResult {
			t.Errorf("DefaultInt %q = %s, want %s", item.query, got, item.defaultResult)
		}
	}
}

func itoa(v int32) string {
	if v < 0 {
		return "-" + itoa(-v)
	}
	if v < 10 {
		return string(rune('0' + v))
	}
	return itoa(v/10) + string(rune('0'+v%10))
}
