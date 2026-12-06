package hutool

import "testing"

// TestIsTypeJSONMatchesHutool 样本与结果取自 hutool 5.8.48 实跑（output/go/oauth2-probe/IsJsonProbe.java、isjson.tsv）\u3002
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
