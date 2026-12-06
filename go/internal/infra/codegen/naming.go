package codegen

import (
	"strings"
	"unicode"
)

// 代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy。

// upperFirst hutool upperFirst：首字符转大写（Java Character#toUpperCase，单字符映射）。
func upperFirst(text string) string {
	for i, r := range text {
		return string(unicode.ToUpper(r)) + text[i+len(string(r)):]
	}
	return ""
}

// lowerFirst hutool lowerFirst：首字符转小写。
func lowerFirst(text string) string {
	for i, r := range text {
		return string(unicode.ToLower(r)) + text[i+len(string(r)):]
	}
	return ""
}

// removePrefix hutool removePrefix：区分大小写地去掉前缀。
func removePrefix(text, prefix string) string {
	if prefix == "" {
		return text
	}
	return strings.TrimPrefix(text, prefix)
}

// equalsIgnoreCase hutool equalsIgnoreCase。
func equalsIgnoreCase(a, b string) bool {
	return strings.ToLower(a) == strings.ToLower(b)
}

// endsWithIgnoreCase hutool endWithIgnoreCase。
func endsWithIgnoreCase(text, suffix string) bool {
	return strings.HasSuffix(strings.ToLower(text), strings.ToLower(suffix))
}

// removeSuffixIgnoreCase hutool removeSuffixIgnoreCase。
func removeSuffixIgnoreCase(text, suffix string) string {
	if suffix != "" && endsWithIgnoreCase(text, suffix) {
		runes := []rune(text)
		return string(runes[:len(runes)-len([]rune(suffix))])
	}
	return text
}

// subBefore hutool subBefore(text, sep, false)：第一个分隔符之前；没有分隔符时为原串。
func subBefore(text string, separator string) string {
	before, _, _ := strings.Cut(text, separator)
	return before
}

// subAfter hutool subAfter(text, sep, false)：第一个分隔符之后；没有分隔符时为空串。
func subAfter(text string, separator string) string {
	_, after, _ := strings.Cut(text, separator)
	return after
}

// toCamelCase hutool toCamelCase(text, '_')：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。
func toCamelCase(text string) string {
	if !strings.Contains(text, "_") {
		return text
	}
	var out strings.Builder
	upper := false
	for _, r := range text {
		switch {
		case r == '_':
			upper = true
		case upper:
			out.WriteRune(unicode.ToUpper(r))
			upper = false
		default:
			out.WriteRune(unicode.ToLower(r))
		}
	}
	return out.String()
}

// toSymbolCase hutool NamingCase#toSymbolCase：驼峰转分隔符形式，连续大写按专有名词保留（`ABCDef` → `ABC_def`）。
func toSymbolCase(text string, symbol rune) string {
	chars := []rune(text)
	var out strings.Builder
	for i, c := range chars {
		if unicode.IsUpper(c) {
			var next rune
			hasNext := i+1 < len(chars)
			if hasNext {
				next = chars[i+1]
			}
			nextLowerOrNone := !hasNext || unicode.IsLower(next)
			switch {
			case i == 0:
				if nextLowerOrNone {
					c = unicode.ToLower(c)
				}
			case chars[i-1] == symbol:
				if nextLowerOrNone {
					c = unicode.ToLower(c)
				}
			case unicode.IsLower(chars[i-1]):
				out.WriteRune(symbol)
				if nextLowerOrNone || (hasNext && next >= '0' && next <= '9') {
					c = unicode.ToLower(c)
				}
			default:
				if hasNext && unicode.IsLower(next) {
					out.WriteRune(symbol)
					c = unicode.ToLower(c)
				}
			}
		}
		out.WriteRune(c)
	}
	return out.String()
}

// toUnderlineCase hutool toUnderlineCase。
func toUnderlineCase(text string) string {
	return toSymbolCase(text, '_')
}

// sanitizeComment CodegenBuilder#sanitizeComment：英文双引号、单引号换成中文引号。
func sanitizeComment(comment string) string {
	return strings.NewReplacer(`"`, "“", `'`, "‘").Replace(comment)
}

// countOf hutool StrUtil.count：不重叠的出现次数。
func countOf(text, needle string) int {
	if needle == "" {
		return 0
	}
	return strings.Count(text, needle)
}

// removeLineContains yudao StrUtils.removeLineContains：按 `\n` 切分（Java split 丢弃末尾空串），去掉包含指定内容的行。
func removeLineContains(content, sequence string) string {
	if content == "" || sequence == "" {
		return content
	}
	lines := strings.Split(content, "\n")
	for len(lines) > 0 && lines[len(lines)-1] == "" {
		lines = lines[:len(lines)-1]
	}
	kept := lines[:0]
	for _, line := range lines {
		if !strings.Contains(line, sequence) {
			kept = append(kept, line)
		}
	}
	return strings.Join(kept, "\n")
}

// underlineToCamel MyBatis Plus NamingStrategy#underlineToCamel：全大写（含数字、`_`、`/`）或同时含大写与 `_`/`/`
// 时先整体转小写，再按 `_` 切分、去掉空段，第一段首字母小写、其余段首字母大写。
func underlineToCamel(name string) string {
	if strings.TrimSpace(name) == "" {
		return ""
	}
	capitalMode, hasUpper, hasSeparator := true, false, false
	for _, r := range name {
		upper := r >= 'A' && r <= 'Z'
		separator := r == '_' || r == '/'
		hasUpper = hasUpper || upper
		hasSeparator = hasSeparator || separator
		if !(upper || separator || (r >= '0' && r <= '9')) {
			capitalMode = false
		}
	}
	if capitalMode || (hasUpper && hasSeparator) {
		name = strings.ToLower(name)
	}
	var out strings.Builder
	for _, part := range strings.Split(name, "_") {
		if strings.TrimSpace(part) == "" {
			continue
		}
		if out.Len() == 0 {
			out.WriteString(lowerFirst(part))
		} else {
			out.WriteString(upperFirst(part))
		}
	}
	return out.String()
}
