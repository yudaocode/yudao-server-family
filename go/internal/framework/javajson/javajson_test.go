package javajson

import (
	"errors"
	"strings"
	"testing"
)

func mustParseValue(t *testing.T, raw string) Value {
	t.Helper()
	value, err := Parse([]byte(raw), 0)
	if err != nil {
		t.Fatalf("Parse(%s): %v", raw, err)
	}
	return value
}

// TestParseKinds 数字按 Jackson 的 getNumberType 分成 Integer、Long、BigInteger、Double（NotifyProbe 的 types 字段）。
func TestParseKinds(t *testing.T) {
	value := mustParseValue(t, `{"i":2147483647,"l":2147483648,"n":-2147483649,"b":9223372036854775808,`+
		`"z":-0,"d":1.0,"e":1e2,"s":"x","t":true,"o":{},"a":[],"x":null}`)
	want := map[string]Kind{
		"i": Int, "l": Long, "n": Long, "b": BigInt, "z": Int, "d": Double, "e": Double, "s": String, "t": Bool,
		"o": Object, "a": Array, "x": Null,
	}
	for key, kind := range want {
		if got := value.Get(key).Kind(); got != kind {
			t.Errorf("%s: kind %d, want %d", key, got, kind)
		}
	}
	if got := value.Get("missing").Kind(); got != Null {
		t.Errorf("missing: %d", got)
	}
	if got := strings.Join(value.Keys(), ","); got != "i,l,n,b,z,d,e,s,t,o,a,x" {
		t.Errorf("keys = %s", got)
	}
}

// TestJSONAndJavaString 期望值来自 NotifyProbe 实跑（stored、formatted 字段）。
func TestJSONAndJavaString(t *testing.T) {
	cases := []struct{ raw, json, java string }{
		{`9007199254740991`, `"9007199254740991"`, `9007199254740991`},
		{`-9007199254740991`, `"-9007199254740991"`, `-9007199254740991`},
		{`9007199254740990`, `9007199254740990`, `9007199254740990`},
		{`9223372036854775807`, `"9223372036854775807"`, `9223372036854775807`},
		{`9223372036854775808`, `9223372036854775808`, `9223372036854775808`},
		{`-0`, `0`, `0`},
		{`-0.0`, `-0.0`, `-0.0`},
		{`1E400`, `"Infinity"`, `Infinity`},
		{`-1e400`, `"-Infinity"`, `-Infinity`},
		{`0.0001`, `1.0E-4`, `1.0E-4`},
		{`10000000.0`, `1.0E7`, `1.0E7`},
		{`12345678.9`, `1.23456789E7`, `1.23456789E7`},
		{`4.9e-324`, `4.9E-324`, `4.9E-324`},
		{`123456789012345678901234567890.5`, `1.2345678901234568E29`, `1.2345678901234568E29`},
		{`{"a":1,"b":[1,"x",null,{"c":2.5}]}`, `{"a":1,"b":[1,"x",null,{"c":2.5}]}`, `{a=1, b=[1, x, null, {c=2.5}]}`},
		{`[[1,2],{"k":null}]`, `[[1,2],{"k":null}]`, `[[1, 2], {k=null}]`},
		{`{}`, `{}`, `{}`},
		{`[]`, `[]`, `[]`},
		{`"\u0000\u001f\"\\\/ 😀\u007f"`, "\"\\u0000\\u001F\\\"\\\\/ 😀\u007f\"", "\x00\x1f\"\\/ 😀\u007f"},
		{`null`, `null`, `null`},
	}
	for _, item := range cases {
		value := mustParseValue(t, item.raw)
		if got := value.JSON(); got != item.json {
			t.Errorf("%s JSON = %s, want %s", item.raw, got, item.json)
		}
		if got := value.JavaString(); got != item.java {
			t.Errorf("%s JavaString = %q, want %q", item.raw, got, item.java)
		}
	}
}

func TestParseDuplicateKeysAndLimits(t *testing.T) {
	value := mustParseValue(t, `{"name":"a","id":1,"name":"b"}`)
	if got := value.JSON(); got != `{"name":"b","id":1}` {
		t.Fatalf("重复的键 = %s", got)
	}
	limits := []string{
		strings.Repeat("[", maxDepth+1) + strings.Repeat("]", maxDepth+1),
		strings.Repeat("1", maxNumberLen+1),
		"0." + strings.Repeat("1", maxNumberLen),
		`{"` + strings.Repeat("k", maxNameLen+1) + `":1}`,
	}
	for _, raw := range limits {
		if _, err := Parse([]byte(raw), 0); !errors.Is(err, ErrLimit) {
			t.Errorf("%.20s...: %v", raw, err)
		}
	}
	ok := []string{
		strings.Repeat("[", maxDepth) + strings.Repeat("]", maxDepth),
		strings.Repeat("1", maxNumberLen),
		`{"` + strings.Repeat("k", maxNameLen) + `":1}`,
	}
	// 属性名按 UTF-8 字节计（Jackson 2.21.4 字节输入实跑：output/go/jackson-name-limit.Af0IO0/java.log）
	names := []struct {
		name    string
		limited bool
	}{
		{strings.Repeat("k", 50000), false},
		{strings.Repeat("k", 50001), true},
		{strings.Repeat("中", 16666), false}, // 49998 字节
		{strings.Repeat("中", 16667), true},  // 50001 字节
		{strings.Repeat("😀", 12500), false}, // 50000 字节
		{strings.Repeat("😀", 12501), true},  // 50004 字节
	}
	for _, item := range names {
		_, err := Parse([]byte(`{"`+item.name+`":1}`), 0)
		if limited := errors.Is(err, ErrLimit); limited != item.limited || (err != nil && !limited) {
			t.Errorf("名称 %d 字节: %v", len(item.name), err)
		}
	}
	// 字符串值按 UTF-16 码元计，名称的字节上限不作用于值
	if _, err := Parse([]byte(`{"k":"`+strings.Repeat("中", 16667)+`"}`), 0); err != nil {
		t.Errorf("字符串值: %v", err)
	}
	for _, raw := range ok {
		if _, err := Parse([]byte(raw), 0); err != nil {
			t.Errorf("%.20s...: %v", raw, err)
		}
	}
	// 请求体根对象的成员已在第 1 层
	if _, err := Parse([]byte(strings.Repeat("[", maxDepth)+strings.Repeat("]", maxDepth)), 1); !errors.Is(err, ErrLimit) {
		t.Errorf("depth 1: %v", err)
	}
}

func TestWithStringOfAndText(t *testing.T) {
	value, err := Parse([]byte(`{"a":1,"code":"x","b":[1]}`), 0)
	if err != nil {
		t.Fatal(err)
	}
	masked := value.With("code", StringOf("**"))
	if masked.JSON() != `{"a":1,"code":"**","b":[1]}` || value.JSON() != `{"a":1,"code":"x","b":[1]}` {
		t.Errorf("got %s，原值 %s", masked.JSON(), value.JSON())
	}
	if value.With("none", StringOf("y")).JSON() != value.JSON() || StringOf("y").With("a", Value{}).JSON() != `"y"` {
		t.Error("没有该键或不是对象时应原样返回")
	}
	if text, ok := masked.Get("code").Text(); !ok || text != "**" {
		t.Errorf("Text = %q %v", text, ok)
	}
	if _, ok := masked.Get("a").Text(); ok {
		t.Error("数字不是 String")
	}
}
