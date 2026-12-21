package user

import "testing"

// UserController#getSimpleUserListByNickname 先用 StrUtil.isBlank 判空，再用 String.trim 处理关键词。
func TestNicknameKeyword(t *testing.T) {
	for _, tc := range []struct {
		input, want string
		search      bool
	}{
		{"", "", false},
		{" \t\u3000", "", false},
		{"\ufeff", "", false},
		{"\u0001\u3000\u0001", "\u3000", true},
		{"\u200c", "", false},
		{" \t芋道\r\n", "芋道", true},
		{"\u3000芋道\u3000", "\u3000芋道\u3000", true},
		{"\u00a0芋道\u00a0", "\u00a0芋道\u00a0", true},
	} {
		if got, search := nicknameKeyword(tc.input); got != tc.want || search != tc.search {
			t.Errorf("nicknameKeyword(%q) = (%q, %t), want (%q, %t)", tc.input, got, search, tc.want, tc.search)
		}
	}
}
