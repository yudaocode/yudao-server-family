// Package str 对照 hutool 5.8.48 的几个字符串判断（StrUtil、JSONUtil），供多个模块共用。
package str

import (
	"strings"
	"unicode"
)

// IsBlankChar CharUtil.isBlankChar：Character.isWhitespace 或 isSpaceChar（Unicode Zs、Zl、Zp），另加 U+FEFF、
// U+202A、U+0000、U+3164、U+2800、U+200C、U+180E（实跑见 output/go/oauth2-probe）。U+0085、U+200B 不算。
func IsBlankChar(r rune) bool {
	switch {
	case unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp):
		return true
	case r >= '\t' && r <= '\r', r >= 0x1c && r <= 0x1f:
		return true
	}
	switch r {
	case 0xfeff, 0x202a, 0x0000, 0x3164, 0x2800, 0x200c, 0x180e:
		return true
	}
	return false
}

// IsBlank StrUtil.isBlank：空串或全部是 IsBlankChar 字符（hutool 6.0.0-M22 的 CharUtil#isBlankChar 与 5.8.48 相同）。
func IsBlank(text string) bool {
	for _, r := range text {
		if !IsBlankChar(r) {
			return false
		}
	}
	return true
}

// Trim StrUtil.trim：去掉首尾的 IsBlankChar 字符。
func Trim(text string) string {
	return strings.TrimFunc(text, IsBlankChar)
}

// IsTypeJSON JSONUtil.isTypeJSON：去掉首尾空白后以 `{`、`}` 或 `[`、`]` 包裹（只看首尾字符，不解析），空白串为 false。
func IsTypeJSON(text string) bool {
	trimmed := Trim(text)
	if len(trimmed) < 2 {
		return false
	}
	first, last := trimmed[0], trimmed[len(trimmed)-1]
	return first == '{' && last == '}' || first == '[' && last == ']'
}

// Value 取指针的值，nil 按空串。
func Value(text *string) string {
	if text == nil {
		return ""
	}
	return *text
}
