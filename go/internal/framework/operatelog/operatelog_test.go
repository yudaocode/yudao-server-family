package operatelog

import "testing"

func ptr(value string) *string { return &value }

func TestDiffFormatsLikeMzt(t *testing.T) {
	diff := (&Diff{}).
		Scalar("name", "角色名称", ptr("a"), ptr("b")).
		Scalar("code", "角色标志", ptr("x"), ptr("x")).
		Scalar("remark", "备注", ptr("旧"), nil).
		Scalar("sort", "显示顺序", nil, ptr("3")).
		ScalarShown("deptId", "部门", ptr("1"), ptr("2"), "研发", "测试").
		Set("postIds", "岗位", []string{"董事长", "CEO"}, []string{"员工"})
	want := "【部门】从【研发】修改为【测试】；【角色名称】从【a】修改为【b】；【岗位】添加了【董事长，CEO】删除了【员工】；" +
		"删除了【备注】：【旧】；【显示顺序】从【空】修改为【3】"
	if got := diff.String(); got != want {
		t.Fatalf("Diff = %q\nwant %q", got, want)
	}
	// 集合元素解析后都是空串时按空内容处理，不输出该字段
	if got := (&Diff{}).Set("postIds", "岗位", []string{""}, nil).String(); got != "" {
		t.Fatalf("空集合差异 = %q", got)
	}
	if got := (&Diff{}).Set("postIds", "岗位", []string{"", ""}, nil).String(); got != "【岗位】添加了【，】" {
		t.Fatalf("两个空名 = %q", got)
	}
}

func TestRequestOperator(t *testing.T) {
	if (Request{}).Operator() != nil {
		t.Fatal("匿名请求的 operator 应为 nil")
	}
	if got := (Request{UserID: 7}).Operator(); got == nil || *got != 7 {
		t.Fatalf("operator = %v", got)
	}
}
