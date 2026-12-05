package captcha

import "testing"

// 与前端 CryptoJS.AES.encrypt(Utf8.parse(word), Utf8.parse(key), {mode: ECB, padding: Pkcs7}) 互通；
// 期望值由 `openssl enc -aes-128-ecb -K <key 的十六进制> -base64 -A` 生成。
func TestAESKnownVectorAndRoundTrip(t *testing.T) {
	const key, plain = "XwKsGlMcdPMEhR1B", `{"x":162.75,"y":5}`
	encrypted, err := encrypt(plain, key)
	if err != nil || encrypted != "JORiJL+z3zPKQqIsVPCGk7R+bWLhkoNHetrLSvQPj1A=" {
		t.Fatalf("encrypt = %q, %v", encrypted, err)
	}
	decrypted, ok, err := decrypt(encrypted, key)
	if err != nil || !ok || decrypted != plain {
		t.Fatalf("decrypt = %q, %v, %v", decrypted, ok, err)
	}
	if got, _ := encrypt("abc", " "); got != "abc" {
		t.Fatalf("空白 key 应原样返回，得到 %q", got)
	}
	if _, ok, err := decrypt("", key); ok || err != nil {
		t.Fatalf("空密文应得到 null")
	}
	if _, _, err := decrypt("!!!", key); err == nil {
		t.Fatalf("非法 Base64 应报错")
	}
	if len(generateKey()) != 16 {
		t.Fatalf("密钥长度应为 16")
	}
}

func TestParsePointLikeJava(t *testing.T) {
	cases := []struct {
		text string
		x, y int32
		key  string
		ok   bool
	}{
		{`{"secretKey":"abc","x":230,"y":5}`, 230, 5, "abc", true},
		{`{"x":162.75,"y":5}`, 162, 5, "", true},
		{`{"x":-0.9,"y":5.0}`, 0, 5, "", true},
		{`{"y":5}`, 0, 5, "", true},
		{`{"x":1e300,"y":5}`, 2147483647, 5, "", true},
		{`{"x":-1e999,"y":5}`, -2147483648, 5, "", true},
		{`{"x":NaN,"y":5}`, 0, 5, "", true},
		{`{"x"}`, 0, 0, "", false},
		{`{"x":"a"}`, 0, 0, "", false},
	}
	for _, c := range cases {
		p, ok := parsePoint(c.text)
		if ok != c.ok || (ok && (p.X != c.x || p.Y != c.y || p.SecretKey != c.key)) {
			t.Errorf("parsePoint(%s) = %+v, %v", c.text, p, ok)
		}
	}
	points := parsePoints(`[{"x":10,"y":20},{"x":30,"y":40},{"x":50,"y":60}]`)
	if len(points) != 3 || points[1].point.X != 30 || points[2].point.Y != 60 {
		t.Fatalf("parsePoints = %+v", points)
	}
	if got := (point{SecretKey: "k", X: 1, Y: -2}).json(); got != `{"secretKey":"k","x":1,"y":-2}` {
		t.Fatalf("json = %s", got)
	}
}
