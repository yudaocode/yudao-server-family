package mail

import (
	"bytes"
	"encoding/base64"
	"strings"
)

// 邮件头的编码与折行。目标是与固定 Java 基线（Hutool 6.0.0-M22 + Angus Mail 2.0.5，经 Spring Boot 3.5.16 引入）发出的
// 邮件头有相同的折行位置：本机实跑的 SMTP 对话见 output/go/mail-smtp-probe，测试用其中的 To、Cc、From 与 ASCII 主题逐字节
// 对照。这里按观察到的规则独立实现（宽度 76、在连续空白的起点折行、地址整个换行并以制表符续行），没有移植 Jakarta Mail
// 源码（EPL-2.0）。编码字一律用 UTF-8 的 B 编码（Java 在 ASCII 占多数时选 Q 编码，编码字的切分也不同），解码结果相同。

// headerLineLimit 折行的目标宽度（Java 实跑同为 76）。
const headerLineLimit = 76

// needsEncoding 含控制字符（制表符除外）或非 ASCII 字节时要编码；CR、LF 也编码，避免邮件头注入。
func needsEncoding(text string) bool {
	for i := 0; i < len(text); i++ {
		if c := text[i]; c < ' ' && c != '\t' || c >= 0x7f {
			return true
		}
	}
	return false
}

// encodeWords 把文本编码成一组不超过 75 个字符的 UTF-8 B 编码字，用空格连接；首个编码字按 used 留出本行已用的宽度。
// 多字节字符不拆开。
func encodeWords(used int, text string) string {
	const overhead = len("=?UTF-8?B?") + len("?=")
	avail := headerLineLimit - used
	var words []string
	for text != "" {
		// 编码后的长度是 overhead + 4*ceil(n/3)，取能放下的最大字节数，再退到字符边界
		maxBytes := max((avail-overhead)/4*3, 1)
		n := min(maxBytes, len(text))
		for n < len(text) && n > 0 && !isRuneStart(text[n]) {
			n--
		}
		if n == 0 { // 单个字符超过可用宽度：整个字符单独成字
			n = 1
			for n < len(text) && !isRuneStart(text[n]) {
				n++
			}
		}
		words = append(words, "=?UTF-8?B?"+base64.StdEncoding.EncodeToString([]byte(text[:n]))+"?=")
		text = text[n:]
		avail = headerLineLimit - 1 // 之后的编码字折到以空格开头的新行
	}
	return strings.Join(words, " ")
}

func isRuneStart(b byte) bool { return b&0xc0 != 0x80 }

// foldText 去掉末尾的空白；本行放不下（已用 used 个字符，宽度 76）时在空白处折行：CRLF 之后保留原来的那个空白字符，
// 新行已用 1 个字符。没有可折的空白时余下部分整段保留。
func foldText(used int, text string) string {
	text = strings.TrimRight(text, " \t\r\n")
	var b strings.Builder
	afterSpace := false
	for used+len(text) > headerLineLimit {
		cut := foldPoint(text, headerLineLimit-used, afterSpace)
		if cut < 0 {
			break
		}
		b.WriteString(text[:cut])
		b.WriteString("\r\n")
		b.WriteByte(text[cut])
		text, used, afterSpace = text[cut+1:], 1, true
	}
	b.WriteString(text)
	return b.String()
}

// foldPoint 折行位置是一段连续空白（空格、制表符）的第一个字符：取位置不超过 width 的最后一个，都超过时取第一个，
// 没有空白时为 -1。afterSpace 表示 text 之前紧挨着空白（那时开头的空白不算新的一段）。
func foldPoint(text string, width int, afterSpace bool) int {
	cut := -1
	for i := 0; i < len(text); i++ {
		space := text[i] == ' ' || text[i] == '\t'
		if space && !afterSpace {
			if i > width && cut >= 0 {
				break
			}
			cut = i
			if i > width {
				break
			}
		}
		afterSpace = space
	}
	return cut
}

// subjectHeader 主题：需要时编码，再按 `Subject: ` 之后的宽度折行。
func subjectHeader(subject string) string {
	const used = len("Subject: ")
	if needsEncoding(subject) {
		return foldText(used, encodeWords(used, subject))
	}
	return foldText(used, subject)
}

// addressText 一个地址：没有名称时只有地址（与 Java 相同，不加尖括号）；名称需要编码时用编码字，含 RFC 5322 特殊字符
// 的 ASCII 名称加引号。
func addressText(name, address string) string {
	if name == "" {
		return address
	}
	var phrase string
	switch {
	case needsEncoding(name):
		phrase = encodeWords(0, name)
	case strings.ContainsAny(name, "()<>@,;:\\\".[]"):
		phrase = `"` + strings.NewReplacer(`\`, `\\`, `"`, `\"`).Replace(name) + `"`
	default:
		phrase = name
	}
	return phrase + " <" + address + ">"
}

// addressList 地址列表：用 `, ` 连接；某个地址（自身先折行）的第一行放不下时，去掉前面逗号后的空格，整个地址换到以
// 制表符开头的新行（制表符按 8 个字符计宽）。
func addressList(used int, addresses []string) string {
	var out []byte
	for i, address := range addresses {
		if i > 0 {
			out = append(out, ", "...)
			used += 2
		}
		text := foldText(0, address)
		firstLine, _, folded := strings.Cut(text, "\r\n")
		if used+len(firstLine) > headerLineLimit {
			out = append(bytes.TrimSuffix(out, []byte(" ")), "\r\n\t"...)
			used = 8
		}
		out = append(out, text...)
		if folded {
			used = len(text) - strings.LastIndex(text, "\r\n") - 2
		} else {
			used += len(text)
		}
	}
	return string(out)
}
