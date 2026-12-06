package hutool

import "testing"

// TestIsBlankMatchesHutool 样本与结果取自 hutool 5.8.48 与 6.0.0-M22 的 StrUtil#isBlank 实跑（两版相同，
// output/go/mail-smtp-probe/BlankProbe.java、out/blank.tsv）。
func TestIsBlankMatchesHutool(t *testing.T) {
	cases := []struct {
		text string
		want bool
	}{
		{"", true}, {" ", true}, {"\t\r\n", true}, {"\u00a0", true}, {"\u3000", true}, {"\ufeff", true},
		{"\u200b", false}, {"\u200c", true}, {"\u0085", false}, {"\u001c", true}, {"\u2028", true}, {"\u3164", true},
		{"\u2800", true}, {"\u180e", true}, {"\u202a", true}, {"\u0000", true}, {" a ", false}, {"\u00a0x", false},
		{"\u2007", true}, {"\u202f", true},
	}
	for _, item := range cases {
		if got := IsBlank(item.text); got != item.want {
			t.Errorf("IsBlank(%q) = %v，hutool 为 %v", item.text, got, item.want)
		}
	}
}

// TestIsTypeJSONMatchesHutool 样本与结果取自 hutool 5.8.48 实跑（output/go/oauth2-probe/IsJsonProbe.java、isjson.tsv）。
func TestIsTypeJSONMatchesHutool(t *testing.T) {
	cases := []struct {
		text string
		want bool
	}{
		{"", false}, {" ", false}, {"{}", true}, {"[]", true}, {" {} ", true}, {"{", false}, {"{x}", true},
		{"[1", false}, {"\u3000{}", true}, {"\t[a]\n", true}, {"{]", false}, {"null", false}, {`"{}"`, false},
		{"\u200b{}", false}, {"{}\u200b", false}, {"\ufeff{}", true}, {"\u00a0{}", true}, {"\u001c{}", true},
		{"\u0000{}", true}, {"{}\u0085", false}, {"[}", false}, {"x{}", false}, {"\u200c{}", true},
		{"{}\u180e", true}, {"\u3164[]", true}, {"\u2800[]", true}, {"\u202a{}", true}, {"\u2028{}", true},
		{"\u3000[] \u2029", true},
	}
	for _, item := range cases {
		if got := IsTypeJSON(item.text); got != item.want {
			t.Errorf("IsTypeJSON(%q) = %v，hutool 为 %v", item.text, got, item.want)
		}
	}
}
