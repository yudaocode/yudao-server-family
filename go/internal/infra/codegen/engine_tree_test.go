package codegen

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// TestGenerateTree 覆盖 CodegenEngine 的树表配置、前端树组件和 Go 生成物。
// 设置专用库 YUDAO_TEST_MYSQL_URL、YUDAO_TEST_POSTGRES_URL、YUDAO_TEST_SQLSERVER_URL 时也执行生成代码中的父级、唯一性和删除校验。
func TestGenerateTree(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	table := fixtures[0].Table
	table.TemplateType = enums.CodegenTemplateTypeTree
	table.ClassName, table.BusinessName, table.TableName = "Category", "category", "infra_test_category"
	columns := []model.CodegenColumn{
		fieldColumn("id", "id", "Long", true),
		fieldColumn("parent_id", "parentId", "Long", false),
		fieldColumn("name", "name", "String", false),
	}
	columns[1].ID, columns[2].ID = 2, 3
	files, err := execute("MYSQL", table, columns)
	if err == nil || len(files) != 0 {
		t.Fatal("树表缺父级列和名称列时不能生成")
	}
	if _, ok := errors.AsType[*exception.ServiceError](err); ok {
		t.Fatalf("树表缺列在 Java 是空指针，应按系统异常：%v", err)
	}
	table.TreeParentColumnID, table.TreeNameColumnID = &columns[1].ID, &columns[2].ID
	columns[1].JavaType = "Integer"
	if files, err := execute("MYSQL", table, columns); err == nil || len(files) != 0 {
		t.Fatal("Integer 父级列不能生成接收 Long 的查询代码")
	}
	columns[1].JavaType = "Long"
	files, err = execute("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	code := map[string]string{}
	for _, file := range files {
		code[filepath.Base(file.Path)] = file.Code
	}
	for name, token := range map[string]string{
		"handler.go": "/category/list", "service.go": "validateTree", "index.ts": "/category/list",
		"index.vue": "handleTree(data, 'id', 'parentId')", "CategoryForm.vue": "<el-tree-select",
	} {
		if !strings.Contains(code[name], token) {
			t.Errorf("%s 缺少 %s", name, token)
		}
		for _, invalid := range []string{"/delete-list", "/page", "queryParams.pageNo", "<Pagination"} {
			if strings.Contains(code[name], invalid) {
				t.Errorf("树表的 %s 不应该出现 %s", name, invalid)
			}
		}
	}
	runGeneratedTests(t, code, "tree")
}

func runGeneratedTests(t *testing.T, code map[string]string, name string) {
	t.Helper()
	if testing.Short() {
		return
	}
	dir, err := os.MkdirTemp("testdata", name+"-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	// SQL Server 用例建的是普通表：表名带上目录名里的随机串，不与库里已有的表或上次强杀留下的表重名
	unique := strings.NewReplacer("infra_test_", "infra_test_"+strings.TrimPrefix(filepath.Base(dir), name+"-")+"_")
	write := func(name, source string) {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(unique.Replace(source)), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	for name, source := range code {
		if strings.HasSuffix(name, ".go") {
			write(name, source)
		}
	}
	probe, err := os.ReadFile("testdata/" + name + "_test.go.txt")
	if err != nil {
		t.Fatal(err)
	}
	write(name+"_test.go", string(probe))
	cmd := exec.Command("go", "test", "-mod=readonly", "-count=1", "-v", "./"+filepath.ToSlash(dir))
	output, err := cmd.CombinedOutput()
	t.Log(string(output))
	if err != nil {
		t.Fatal(err)
	}
	// 没有指定数据库时生成代码的真库用例没有执行，在外层同样标成跳过
	for _, line := range strings.Split(string(output), "\n") {
		if skipped, ok := strings.CutPrefix(strings.TrimSpace(line), "--- SKIP: "); ok {
			skipped, _, _ = strings.Cut(skipped, " ")
			t.Run(skipped, func(t *testing.T) { t.Skip("生成代码的用例没有执行") })
		}
	}
}
