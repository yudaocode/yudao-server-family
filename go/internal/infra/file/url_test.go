package file

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
)

// TestParseErrorsHideInput URL 与配置数字无法解析时只返回固定分类：系统异常的消息会写进应用日志与 API 错误日志，
// 不能带出原 URL 的查询串、用户信息或配置里的原值。
func TestParseErrorsHideInput(t *testing.T) {
	for _, raw := range []string{
		"https://user:pass@example.invalid/a.png?sig=secret-sig\x7f",
		"https://example.invalid:bad-port/a.png?sig=secret-sig",
		"https://[::1/a.png?sig=secret-sig",
	} {
		_, err := removeURLQuery(raw)
		if !errors.Is(err, errFileURLParse) || strings.Contains(err.Error(), "secret") || strings.Contains(err.Error(), "pass") {
			t.Errorf("removeURLQuery(%q) 的错误: %v", raw, err)
		}
	}
	if _, err := convertString(json.Number("1e999")); !errors.Is(err, errNumberFormat) {
		t.Errorf("convertString 超范围: %v", err)
	}
	if _, err := numberToInt("1e999"); !errors.Is(err, errNumberFormat) {
		t.Errorf("numberToInt 超范围: %v", err)
	}
}
