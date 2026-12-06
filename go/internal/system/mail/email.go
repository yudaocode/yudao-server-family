package mail

import "regexp"

// emailPattern Hutool 5.8.48 RegexPool.EMAIL（PatternPool.EMAIL 带 CASE_INSENSITIVE，没有 UNICODE_CASE，只按 ASCII
// 忽略大小写）。Go 的 (?i) 按 Unicode 折叠（`ſ`、开尔文符号 K 会匹配 s、k），所以不用 (?i)，把字符类里的 a-z 写成 a-zA-Z。
var emailPattern = regexp.MustCompile(`^(?:(?:[a-zA-Z0-9!#$%&'*+/=?^_` + "`" + `{|}~-]+(?:\.[a-zA-Z0-9!#$%&'*+/=?^_` + "`" +
	`{|}~-]+)*|"(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21\x23-\x5b\x5d-\x7f]|\\[\x01-\x09\x0b\x0c\x0e-\x7f])*")@(?:(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?|\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?|[a-zA-Z0-9-]*[a-zA-Z0-9]:(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21-\x5a\x53-\x7f]|\\[\x01-\x09\x0b\x0c\x0e-\x7f])+)\]))$`)

// isEmail Hutool Validator.isEmail：整串匹配 RegexPool.EMAIL。
func isEmail(value string) bool {
	return emailPattern.MatchString(value)
}
