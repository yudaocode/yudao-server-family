package web

import "testing"

// TestPropBoolMarkerAndEmptyIndex WebDataBinder#doBind：字段本身 > `_name` 标记（false）> `name[]`
// （Spring 6.2.19 实跑 time-range-spring-probe-r9.tsv；e2e MyNotifyMessageIsolationTest.test_read_status_marker）。
func TestPropBoolMarkerAndEmptyIndex(t *testing.T) {
	cases := []struct {
		query string
		want  string
	}{
		{"", "null"},
		{"_readStatus=", "false"},
		{"_readStatus=x", "false"},
		{"_readStatus=&readStatus[]=true", "false"},
		{"readStatus[]=true", "true"},
		{"readStatus=true&_readStatus=", "true"},
		{"readStatus=false&readStatus[]=true", "false"},
	}
	for _, item := range cases {
		got, err := ParamsFromQuery(item.query).PropBool("readStatus")
		if err != nil {
			t.Fatalf("%q: %v", item.query, err)
		}
		text := "null"
		if got != nil {
			text = map[bool]string{true: "true", false: "false"}[*got]
		}
		if text != item.want {
			t.Errorf("%q = %s，期望 %s", item.query, text, item.want)
		}
	}
}
