package codegen

import (
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// TestGenerateMaster 一对多、共享主键的一对一、无主键的三类子表均需生成可编译代码。
func TestGenerateMaster(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	table := fixtures[0].Table
	table.TemplateType = enums.CodegenTemplateTypeMasterNormal
	table.ClassName, table.BusinessName, table.TableName = "Order", "orders", "infra_test_order"
	columns := []model.CodegenColumn{fieldColumn("id", "id", "Long", true), fieldColumn("name", "name", "String", false)}
	columns[0].ID, columns[1].ID = 1, 2
	child := table
	many := db.Bit(true)
	child.TemplateType, child.SubJoinColumnID, child.SubJoinMany = enums.CodegenTemplateTypeSub, &columns[1].ID, &many
	child.ClassName, child.TableName = "Item", "infra_test_item"
	detail := child
	detail.ClassName, detail.TableName, detail.SubJoinMany, detail.SubJoinColumnID = "Detail", "infra_test_detail", nil, &columns[0].ID
	nopk := child
	nopk.ClassName, nopk.TableName = "Nopk", "infra_test_nopk"
	join := fieldColumn("order_id", "orderId", "Long", false)
	join.ID = 2
	sort := fieldColumn("sort", "sort", "Integer", false)
	sort.ID = 2
	name := columns[1]
	name.ID = 3
	files, err := executeWithSubs("MYSQL", table, columns, []model.CodegenTable{child, detail, nopk},
		[][]model.CodegenColumn{{columns[0], join, name}, columns, {name, sort}})
	if err != nil {
		t.Fatal(err)
	}
	code := map[string]string{}
	var frontend []string
	for _, file := range files {
		code[filepath.Base(file.Path)] = file.Code
		if strings.HasPrefix(file.Path, "yudao-ui-") {
			frontend = append(frontend, filepath.Base(file.Path))
		}
	}
	// 顺序同 CodegenEngine 的 FRONT_TEMPLATES：子表表单在 api 之前
	if want := []string{"index.vue", "OrderForm.vue", "ItemForm.vue", "DetailForm.vue", "NopkForm.vue", "index.ts"}; !slices.Equal(frontend, want) {
		t.Errorf("前端文件顺序 %v，应为 %v", frontend, want)
	}
	for name, token := range map[string]string{
		"handler.go": "/order/item/list-by-order-id", "service.go": "Transaction(", "index.ts": "/order/detail/get-by-id",
		"ItemForm.vue": "getItemListByOrderId", "OrderForm.vue": "data.items = itemFormRef.value.getData()", "NopkForm.vue": "getNopkListBySort",
	} {
		if !strings.Contains(code[name], token) {
			t.Errorf("%s 缺少 %s", name, token)
		}
	}
	// 生成的路由同步声明接口文档
	for _, token := range []string{
		`web.JSONBody[OrderSaveReqVO](), web.Result[web.Long]()`, `web.Result[web.PageResult[OrderRespVO]]()`,
		`web.QueryParam("orderId", "integer", true), web.Result[[]Item]()`, `web.QueryParam("id", "integer", true), web.Result[Detail]()`,
	} {
		if !strings.Contains(code["handler.go"], token) {
			t.Errorf("handler.go 缺少 %s", token)
		}
	}
	if n := strings.Count(code["model.go"], "autoIncrement:false"); n != 1 {
		t.Errorf("只有共享主键的子表关掉自增，实际 %d 处", n)
	}
	runGeneratedTests(t, code, "master")
}
