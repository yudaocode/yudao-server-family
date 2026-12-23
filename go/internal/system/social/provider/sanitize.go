package provider

// 令牌与原始数据的脱敏，对应 Rust service.rs 的 scrub_value、stored_json、fit_column、scrubbed_json 与 save_social_user
// 里的令牌清理。Rust 把它们放在 service 层，这里放在 provider 包供 Go service 直接使用。

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strings"
	"unicode/utf8"
)

// RawInfoMaxChars 原始数据列（raw_token_info、raw_user_info）保存的最大字符数。
const RawInfoMaxChars = 1024

const truncatedJSON = `{"truncated":true}`

// 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线）。
var credentialKeys = map[string]struct{}{
	"accesstoken": {}, "refreshtoken": {}, "idtoken": {}, "accesscode": {}, "code": {}, "oauthtoken": {},
	"oauthtokensecret": {}, "sessionkey": {}, "mackey": {}, "userticket": {}, "token": {}, "secret": {},
}

func isCredentialKey(key string) bool {
	normalized := strings.ToLower(strings.ReplaceAll(key, "_", ""))
	_, ok := credentialKeys[normalized]
	return ok
}

// scrubValue 递归删除凭据字段，原地修改。
func scrubValue(value any) {
	switch v := value.(type) {
	case map[string]any:
		for key, item := range v {
			if isCredentialKey(key) {
				delete(v, key)
				continue
			}
			scrubValue(item)
		}
	case []any:
		for _, item := range v {
			scrubValue(item)
		}
	}
}

// marshal 序列化成紧凑 JSON，不转义 <、>、&（同 Jackson、serde_json）。map 的键按字典序输出。
func marshal(value any) (string, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return "", err
	}
	return strings.TrimSuffix(buf.String(), "\n"), nil
}

// unmarshal 解析 JSON，数字保留原文（json.Number），文本后不允许有多余内容。
func unmarshal(data []byte) (any, error) {
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	var value any
	if err := dec.Decode(&value); err != nil {
		return nil, err
	}
	// 值之后只允许空白（serde_json::from_str 同样拒绝多余内容）
	if _, err := dec.Token(); err != io.EOF {
		return nil, errTrailingData
	}
	return value, nil
}

var errTrailingData = errors.New("trailing data after JSON value")

// FitColumn 超过列宽（RawInfoMaxChars 个字符）时返回 {"truncated":true}，不存截断后不合法的半个 JSON。
func FitColumn(text string) string {
	if utf8.RuneCountInString(text) > RawInfoMaxChars {
		return truncatedJSON
	}
	return text
}

// RawTokenJSON 保存用的令牌 JSON（raw_token_info）：访问令牌、刷新令牌、idToken、accessCode、code、
// oauthToken(Secret)、macKey 置为 null，字段按 Jackson 顺序且输出 null，超过列宽存 {"truncated":true}。
func (t AuthToken) RawTokenJSON() (string, error) {
	t.AccessToken = nil
	t.RefreshToken = nil
	t.IDToken = nil
	t.AccessCode = nil
	t.Code = nil
	t.OauthToken = nil
	t.OauthTokenSecret = nil
	t.MacKey = nil
	text, err := marshal(t)
	if err != nil {
		return "", err
	}
	return FitColumn(text), nil
}

// RawUserInfoJSON 保存用的用户数据 JSON（raw_user_info）：递归删除凭据字段，键按字典序（fastjson JSONObject 为 HashMap
// 顺序，Rust 取排序），nil 为 null，超过列宽存 {"truncated":true}。不修改入参。
func RawUserInfoJSON(value any) (string, error) {
	text, err := marshal(value)
	if err != nil {
		return "", err
	}
	copied, err := unmarshal([]byte(text))
	if err != nil {
		return "", err
	}
	scrubValue(copied)
	if text, err = marshal(copied); err != nil {
		return "", err
	}
	return FitColumn(text), nil
}

// ScrubJSON 返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则 ok 为 false（库里可能有 Java 写入的完整令牌）。
func ScrubJSON(text string) (string, bool) {
	value, err := unmarshal([]byte(text))
	if err != nil {
		return "", false
	}
	scrubValue(value)
	out, err := marshal(value)
	if err != nil {
		return "", false
	}
	return out, true
}
