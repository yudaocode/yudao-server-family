package file

import (
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
)

// TestRemoveURLQueryFollowsJava 控制字符、不完整的 `%`、java.net.URL 解析不了的地址。{workdir} 是进程的工作目录。期望值来自
// 固定 Java 服务登记文件后的返回，以及 hutool 5.8.48、JDK 17 的实跑。
func TestRemoveURLQueryFollowsJava(t *testing.T) {
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for input, want := range map[string]string{
		"http://cdn.example/a\x01.png?x=1":      "http://cdn.example/a%01.png",
		"http://cdn.example/a\x7f.png?x=1":      "http://cdn.example/a%7F.png",
		"http://cdn.example/a\tb.png?x=1":       "http://cdn.example/a%09b.png",
		"http://cdn.example/a\nb.png?x=1":       "http://cdn.example/a%0Ab.png",
		"http://cdn.example/a\x00b.png?x=1":     "http://cdn.example/a%00b.png",
		"http://cdn.example/a\x1f.png?x=1":      "http://cdn.example/a%1F.png",
		"http://cdn.example/a.png?x=1\x01":      "http://cdn.example/a.png",
		"\x01http://cdn.example/a.png?x=1":      "http://cdn.example/a.png",
		" \thttp://cdn.example/a.png?x=1\n":     "http://cdn.example/a.png",
		"http://cdn.ex\x01ample/a.png?x=1":      "file:{workdir}/http:/cdn.ex%01ample/a.png%3Fx=1",
		"http://cdn.example/a.png#\x01?x":       "http://cdn.example/a.png",
		"http://cdn.example/a%01.png?x=1":       "http://cdn.example/a%01.png",
		"http://cdn.example/a\u0085.png?x=1":    "http://cdn.example/a%C2%85.png",
		"http://cdn.example/a\u00a0.png?x=1":    "http://cdn.example/a%C2%A0.png",
		"http://cdn.example/a\u2028.png?x=1":    "http://cdn.example/a%E2%80%A8.png",
		"http://cdn.example/a\x01.png":          "http://cdn.example/a\x01.png",
		"http://us\x01er@cdn.example/a.png?x=1": "http://cdn.example/a.png",
		"http://cdn.example:80\x01/a.png?x=1":   "file:{workdir}/http:/cdn.example:80%01/a.png%3Fx=1",
		"http://cdn.example/x/\x01/a.png?x=1":   "http://cdn.example/x/%01/a.png",
		"ht\x01tp://cdn.example/a.png?x=1":      "file:{workdir}/ht%01tp:/cdn.example/a.png%3Fx=1",
		"http://cdn.example/a\u3000.png?x=1":    "http://cdn.example/a%E3%80%80.png",
		"http://cdn.example/a.png\x01#f?x=1":    "http://cdn.example/a.png%01",
		"http://a.com/a%zz?z":                   "http://a.com/a%25zz",
		"http://a.com:/x?y":                     "http://a.com/x",
		"../a//b?x":                             "file:{workdir}/../a/b%3Fx",
		"/a/b?x":                                "file:/a/b%3Fx",
		"s3://bucket/a.png?x=1":                 "file:{workdir}/s3:/bucket/a.png%3Fx=1",
		"http://a.com:x/y?z":                    "file:{workdir}/http:/a.com:x/y%3Fz",
		"http://a\u0085b.com/x?y":               "http://a\u0085b.com/x",
		"http://a\u2047b.com/x?y":               "file:{workdir}/http:/a%E2%81%87b.com/x%3Fy",
		"http://a\uff20b.com/x?y":               "file:{workdir}/http:/a%EF%BC%A0b.com/x%3Fy",
		"http://a\uff0fb.com/x?y":               "file:{workdir}/http:/a%EF%BC%8Fb.com/x%3Fy",
		"http://a\u2a74b.com/x?y":               "file:{workdir}/http:/a%E2%A9%B4b.com/x%3Fy",
		"http://a\u2103b.com/x?y":               "http://a\u2103b.com/x",
		"http://a\u3002b.com/x?y":               "http://a\u3002b.com/x",
		"mailto: ?x":                            "mailto:",
		"mailto:?x":                             "mailto:",
		"mailto:a@b?x?y":                        "mailto:/a@b%3Fx",
		"mailto:a@b/c?x":                        "mailto:/a@b/c",
		"jar:http://a.com/x!/y?z":               "jar:/http://a.com/x!/y",
		"jar:file:/a/b.jar!/c d?z":              "jar:/file:/a/b.jar!/c%20d",
		"jrt://a/b?z":                           "jrt://a/b",
		"jrt:/a/b?z":                            "jrt:/a/b",
		"file:/a/b?z":                           "file:/a/b",
		"file:///a/b?z":                         "file:/a/b",
		"file://h/a/b?z":                        "file://h/a/b",
		"file:a/b?z":                            "file:/a/b",
		"ftp://u:p@h:21/a?b":                    "ftp://h:21/a",
		"HTTP://A.com:0/x?y":                    "http://A.com:0/x",
		"http://a.com:-1/x?y":                   "http://a.com/x",
		"http://a.com:+80/x?y":                  "http://a.com:80/x",
		"http://a.com:-2/x?y":                   "file:{workdir}/http:/a.com:-2/x%3Fy",
		"http://a@b@c/x?y":                      "http:/x",
		"http:////a/b?c":                        "http:////a/b",
		"http:///a/b?c":                         "http:/a/b",
		"http:a/b?c":                            "http:/a/b",
		"http:?c":                               "http:",
		"http://?c":                             "http:",
		"http://a.com?c":                        "http://a.com",
		"http://a.com/?c":                       "http://a.com/",
		"http://a.com//?c":                      "http://a.com/",
		"http://a.com//x//y//?c":                "http://a.com//x//y/",
		"http://a.com/ x /?c":                   "http://a.com/x/",
		"http://a.com/x/ ?c":                    "http://a.com/x",
		"http://a.com/a%2Fb?c":                  "http://a.com/a%2Fb",
		"http://a.com/a+b%2B?c":                 "http://a.com/a+b+",
		"http://a.com/%ff%E4?c":                 "http://a.com/%EF%BF%BD%EF%BF%BD",
		"http://a.com/%4?c":                     "http://a.com/%254",
		"http://a.com/a%?c":                     "http://a.com/a%25",
		"http://[::1]:80/a?b":                   "http://[::1]:80/a",
		"http://[::1%lo0]/a?b":                  "http://[::1%lo0]/a",
		"http://[::ffff:1.2.3.4]/a?b":           "http://[::ffff:1.2.3.4]/a",
		"http://[1.2.3.4]/a?b":                  "file:{workdir}/http:/%5B1.2.3.4%5D/a%3Fb",
		"url:http://a.com/x?y":                  "http://a.com/x",
		"URL:URL:http://a.com/x?y":              "file:{workdir}/URL:URL:http:/a.com/x%3Fy",
		"http://a.com/../x/./y?z":               "http://a.com/../x/./y",
		"http://a.com/x;v=1/y?z":                "http://a.com/x;v=1/y",
		"http://a.com/x\\y?z":                   "http://a.com/x%5Cy",
		"?x":                                    "file:{workdir}/%3Fx",
		"a?x":                                   "file:{workdir}/a%3Fx",
		"/?x":                                   "file:/%3Fx",
		"//a/b?x":                               "file:/a/b%3Fx",
	} {
		want = strings.Replace(want, "{workdir}", encodeURLPath(dir), 1)
		if got, err := removeURLQuery(input); err != nil || got != want {
			t.Errorf("removeURLQuery(%q) = %q, %v，应为 %q", input, got, err, want)
		}
	}
}

// TestParseErrorsHideInput URL 与配置数字无法解析时只返回固定分类：系统异常的消息会写进应用日志与 API 错误日志，
// 不能带出原 URL 的查询串、用户信息或配置里的原值。
func TestParseErrorsHideInput(t *testing.T) {
	if _, err := removeURLQuery("classpath:a.png?sig=secret-sig"); !errors.Is(err, errFileURLParse) || strings.Contains(err.Error(), "secret") {
		t.Errorf("removeURLQuery 的错误: %v", err)
	}
	if _, err := removeURLQuery("https://[::1/a.png?sig=secret-sig"); !errors.Is(err, errFileURLParse) || strings.Contains(err.Error(), "secret") {
		t.Errorf("畸形 HTTP URL 的错误: %v", err)
	}
	// 溢出的小数照 Java 写成 Infinity（config_number_probe.tsv），这里只剩无法解析的数字文本
	if _, err := convertString(json.Number("secret.1")); !errors.Is(err, errNumberFormat) || strings.Contains(err.Error(), "secret") {
		t.Errorf("convertString 无法解析: %v", err)
	}
	if _, err := numberToInt("1e999"); !errors.Is(err, errNumberFormat) {
		t.Errorf("numberToInt 超范围: %v", err)
	}
}
