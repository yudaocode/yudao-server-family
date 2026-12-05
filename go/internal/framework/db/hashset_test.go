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
