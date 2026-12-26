package web

import "testing"

// 期望来自 JDK `new java.net.URL(spec)` 实跑（output/go/spring-probe/result-url.log，Hibernate URLValidator 先这样解析）。
func TestJavaURLValid(t *testing.T) {
	cases := []struct {
		spec string
		ok   bool
	}{
		{"http://a.com", true},
		{"http://a.com:80/x", true},
		{"http://a.com:x/x", false},
		{"http://a.com:/x", true},
		{"http://a.com:-1/", true},
		{"http://a.com:-2/", false},
		{"http://a.com:+80/", true},
		{"http://a.com:99999999999/", false},
		{"http://a.com:65536/", true},
		{"http://u@a.com:8x/", false},
		{"http://u@v@a.com:8x/", true},
		{"http://[::1]:80/", true},
		{"http://[::1/", false},
		{"http://[::1]x/]\tMalformedURLException: Invalid authority field: [::1", false},
		{"http://[::1]:y/", false},
		{"http://a.com:8x?q", false},
		{"http://a.com?x:y", true},
		{"http://a.com/p:8x", true},
		{"http://a.com#:8x", true},
		{"http://a.com:8x#f", false},
		{"  http://a.com:8x ", false},
		{"url:http://a.com", true},
		{"URL:http://a.com:8x", false},
		{"HTTP://a.com", true},
		{"https://a.com:443", true},
		{"ftp://a.com:2x", false},
		{"file:///tmp/a", true},
		{"file://h:9x/a", false},
		{"jar:http://a.com!/x", true},
		{"jar:http://a.com/x", false},
		{"mailto:a@b.com", true},
		{"jrt:/java.base", true},
		{"http:", true},
		{"http:a.com:8x", true},
		{"http:/a.com:8x", true},
		{"http://", true},
		{"http://:80", true},
		{"http://a.com:8 0/", false},
		{"1http://a.com", false},
		{"ht tp://a.com", false},
		{"x-y://a", false},
		{"data:text/plain,1", false},
		{"http://a.com:٨٠/", true},
		{"http://a.com:0x50/", false},
		{"http:\\\\a.com:8x", true},
		{"http://a\x01b.com/", false},
		{"http://a\x7fb.com/", false},
		{"http://a\u0085b.com/", true},
		{"http://a\u2047b.com/", false},
		{"http://a\uff20b.com/", false},
		{"http://a\u2103b.com/", true},
		{"ftp://a\x01b.com/", false},
		{"jar:http://a\x01b.com/x!/y", false},
		{"mailto:a\x01b", true},
		{"mailto: ?x", true},
		{"mailto:", false},
		{"http://us\x01er@a.com/", true},
		{"http://a.com/\x01", true},
	}
	for _, item := range cases {
		if got := javaURLValid(item.spec); got != item.ok {
			t.Errorf("%q: got %v want %v", item.spec, got, item.ok)
		}
	}
}
