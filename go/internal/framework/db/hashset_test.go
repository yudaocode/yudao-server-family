package db

import (
	"slices"
	"testing"
)

// 期望值由 JDK 21 jshell 对 `new HashSet<Long>()` 逐个 add 后打印得到。
func TestHashSetOrderMatchesJava(t *testing.T) {
	cases := []struct{ in, want []int64 }{
		{[]int64{1, 2, 17, 3, 33}, []int64{1, 17, 33, 2, 3}},
		{[]int64{100, 5, 1024, 2048, 7, 16, 32, 48, 64}, []int64{1024, 2048, 16, 32, 48, 64, 100, 5, 7}},
		{[]int64{25, 24, 23, 22, 21, 20, 19, 18, 17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1},
			[]int64{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25}},
		{[]int64{5000000000, 1, -1, 65536, 65537, 131072}, []int64{-1, 65537, 1, 65536, 131072, 5000000000}},
		{[]int64{3, 3, 1, 1}, []int64{1, 3}},
	}
	for _, c := range cases {
		if got := HashSetOrder(c.in); !slices.Equal(got, c.want) {
			t.Errorf("HashSetOrder(%v) = %v, want %v", c.in, got, c.want)
		}
	}
	if Normalize(nil) != nil {
		t.Error("Normalize(nil) 应为 nil")
	}
}

// null 的 hash 为 0：与 0 号桶的编号按插入顺序排列，只保留一个 null。
func TestNullableLongSetKeepsNullMembers(t *testing.T) {
	p := func(v int64) *int64 { return &v }
	render := func(values []*int64) []any {
		result := make([]any, len(values))
		for i, v := range values {
			if v != nil {
				result[i] = *v
			}
		}
		return result
	}
	cases := []struct {
		in   []*int64
		want []any
	}{
		{[]*int64{p(3), nil, p(1)}, []any{nil, int64(1), int64(3)}},
		{[]*int64{p(16), nil, p(2), nil}, []any{int64(16), nil, int64(2)}},
		{[]*int64{nil}, []any{nil}},
	}
	for _, c := range cases {
		if got := render(HashSetOrderNullable(c.in)); !slices.Equal(got, c.want) {
			t.Errorf("HashSetOrderNullable(%v) = %v, want %v", render(c.in), got, c.want)
		}
	}

	var set NullableLongSet
	if err := set.Scan("[5,null,17,5]"); err != nil {
		t.Fatal(err)
	}
	if got := render(set); !slices.Equal(got, []any{nil, int64(17), int64(5)}) {
		t.Errorf("Scan = %v", got)
	}
	if !set.HasNull() || !slices.Equal(set.IDs(), []int64{17, 5}) {
		t.Errorf("HasNull/IDs = %v/%v", set.HasNull(), set.IDs())
	}
	value, err := set.Value()
	if err != nil || value != "[null,17,5]" {
		t.Errorf("Value = %v, %v", value, err)
	}
	if set.Equal(NormalizeNullable([]*int64{p(17), p(5)})) || !set.Equal(NormalizeNullable([]*int64{p(5), p(17), nil})) {
		t.Error("Equal 应逐个比较（null 只等于 null）")
	}
	var empty NullableLongSet
	if err := empty.Scan(" "); err != nil || empty != nil || empty.Equal(NullableLongSet{}) {
		t.Errorf("空白文本应读成 nil，且 nil 与空集合不相等：%v %v", empty, err)
	}
}
