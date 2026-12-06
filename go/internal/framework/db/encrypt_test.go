package db

import "testing"

// 期望值来自 hutool 5.8.48（JDK 17.0.17）以默认密钥实跑：output/go/datasource-probe。
func TestEncryptorMatchesHutool(t *testing.T) {
	e, err := NewEncryptor(DefaultEncryptorPassword)
	if err != nil {
		t.Fatal(err)
	}
	encrypted := map[string]string{
		"":                 "AOY0PxDQpIocg5/NKCUmKA==",
		"secret":           "6SAQOExK582dHFVSfjvmMg==",
		"密码 p@ss":          "vJR7JSXbnYzu31rJDjYZpA==",
		"0123456789abcdef": "hBn+JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=",
		"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx": "SM7Oc/Aogw1gYhUCYNoDPkjOznPwKIMNYGIVAmDaAz4MzuubJVil4CoHaFqsR1Q4",
	}
	for plain, want := range encrypted {
		if got := e.EncryptBase64(plain); got != want {
			t.Errorf("EncryptBase64(%q) = %s，期望 %s", plain, got, want)
		}
		if got, err := e.DecryptStr(want); err != nil || got != plain {
			t.Errorf("DecryptStr(%s) = %q, %v", want, got, err)
		}
	}
	decrypted := map[string]string{
		"":                                 "",
		"6SAQOExK582dHFVSfjvmMg==":         "secret",
		"6SAQOExK582dHFVSfjvmMg":           "secret",
		" 6SAQOExK582dHFVSfjvmMg==\n":      "secret",
		"e92010384c4ae7cd9d1c55527e3be632": "secret",
		"E92010384C4AE7CD9D1C55527E3BE632": "secret",
	}
	for input, want := range decrypted {
		if got, err := e.DecryptStr(input); err != nil || got != want {
			t.Errorf("DecryptStr(%q) = %q, %v，期望 %q", input, got, err, want)
		}
	}
	for _, input := range []string{
		"6SAQOExK582dHFVSfjvmMg=={", "zz6SAQOExK582dHFVSfjvmMg==", "92010384c4ae7cd9d1c55527e3be632", "abc", "AAAA",
		"6SAQOExK582dHFVSfjvm",
	} {
		if got, err := e.DecryptStr(input); err == nil {
			t.Errorf("DecryptStr(%q) = %q，期望失败", input, got)
		}
	}
	// URL 安全字母表同样可解（hutool 解码表兼容两种字母表）；构造一段含 + 与 / 的密文验证
	plain := "0123456789abcdef"
	urlSafe := "hBn-JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig="
	if got, err := e.DecryptStr(urlSafe); err != nil || got != plain {
		t.Errorf("URL 安全字母表：%q, %v", got, err)
	}
	if _, err := NewEncryptor("short"); err == nil {
		t.Error("密钥长度不对应报错")
	}
}
