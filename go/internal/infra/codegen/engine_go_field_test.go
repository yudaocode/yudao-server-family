package codegen

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/infra/model"
)

// TestGoFieldName 任意合法 Java 属性名到导出 Go 字段名的映射：Go 不认的字符按码点写成 U 加十六进制，首字符不是大写
// 字母时加 X（60afe45 复验：$price 生成 X$price 编译不过、ZIP 下载 500）。组合记号与预组合字母用字节转义写，避免编辑器
// 归一化。
func TestGoFieldName(t *testing.T) {
	for javaField, want := range map[string]string{
		"id": "ID", "name": "Name", "ordinaryPrice": "OrdinaryPrice", "_1": "X_1", "x_1": "X_1", "$price": "U0024price",
		"a$b": "AU0024b", "$": "U0024", "价格": "X价格", "": "X", "a‿b": "AU203Fb",
		"e\xcc\x81": "EU0301", "\xc3\xa9": "\xc3\x89", "Ⅻx": "U216Bx", "ǆa": "Ǆa", "ID": "ID", "a\xf0\x9f\x98\x80": "AU1F600",
	} {
		if got := goFieldName(javaField); got != want {
			t.Errorf("goFieldName(%q) = %q，应为 %q", javaField, got, want)
		}
	}
}

func fieldColumn(name, javaField, javaType string, primary bool) model.CodegenColumn {
	return model.CodegenColumn{ColumnName: name, ColumnComment: name + "说明", JavaType: javaType, JavaField: javaField,
		HTMLType: "input", ListOperationCondition: "=", PrimaryKey: db.Bit(primary), Nullable: true,
		CreateOperation: db.Bit(!primary), UpdateOperation: true,
		ListOperation: db.Bit(!primary && javaType != "LocalDateTime" && javaField != "creator"), ListOperationResult: true}
}

// TestGoFieldsUniqueNoSkip 重名的映射按列顺序加 _2、_3，每一列都进 model、请求、响应与分页，JSON 名照原属性名、gorm 列名
// 照原列名（修订前 _1 与 x_1 都是 X_1，第二列被略过，写库为 NULL、详情缺字段）；业务主键表里普通的 id 列为 ID_2、page 为
// Page_2（避开 PageReqVO.Page），恰为 CreatedAt、UpdatedAt 的字段关掉 gorm 的自动填时间。生成的代码过 go vet。
func TestGoFieldsUniqueNoSkip(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	table := fixtures[0].Table
	table.BusinessName = "fieldcheck"
	columns := []model.CodegenColumn{
		fieldColumn("inventory_no", "inventoryNo", "Long", true),
		fieldColumn("price", "$price", "String", false),
		fieldColumn("u1", "_1", "String", false),
		fieldColumn("x1", "x_1", "String", false),
		fieldColumn("x12", "x_1_2", "String", false),
		fieldColumn("id", "id", "Long", false),
		fieldColumn("page", "page", "Integer", false),
		fieldColumn("created_at", "createdAt", "LocalDateTime", false),
		fieldColumn("updated_at", "updatedAt", "Long", false),
		fieldColumn("creator", "creator", "String", false),
	}
	ctx, err := newGenContext("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{"price": "U0024price", "u1": "X_1", "x1": "X_1_2", "x12": "X_1_2_2", "id": "ID_2",
		"page": "Page_2", "created_at": "CreatedAt", "updated_at": "UpdatedAt"}
	if len(ctx.Go.ModelColumns) != len(want) || len(ctx.Go.SaveColumns) != len(want) || len(ctx.Go.PageColumns) != len(want)-1 ||
		len(ctx.Go.RespColumns) != len(columns) {
		t.Fatalf("model %d 列、请求 %d 列、分页 %d 列、响应 %d 列", len(ctx.Go.ModelColumns), len(ctx.Go.SaveColumns),
			len(ctx.Go.PageColumns), len(ctx.Go.RespColumns))
	}
	for _, c := range ctx.Go.ModelColumns {
		if c.Go.Field != want[c.ColumnName] {
			t.Errorf("%s 字段 %s，应为 %s", c.ColumnName, c.Go.Field, want[c.ColumnName])
		}
	}
	if ctx.Go.PKField != "InventoryNo" || ctx.Go.PrimaryColumn != "inventory_no" || ctx.Go.PKJSON != "inventoryNo" {
		t.Fatalf("主键 %s %s %s", ctx.Go.PKField, ctx.Go.PrimaryColumn, ctx.Go.PKJSON)
	}
	files, err := execute("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	code := map[string]string{}
	for _, file := range files {
		if strings.HasSuffix(file.Path, ".go") {
			code[filepath.Base(file.Path)] = file.Code
		}
	}
	for file, lines := range map[string][]string{
		"model.go": {"U0024price *string `gorm:\"column:price\"`", "X_1 *string `gorm:\"column:u1\"`",
			"X_1_2 *string `gorm:\"column:x1\"`", "X_1_2_2 *string `gorm:\"column:x12\"`", "ID_2 *int64 `gorm:\"column:id\"`",
			"Page_2 *int32 `gorm:\"column:page\"`", "CreatedAt *time.Time `gorm:\"column:created_at;autoCreateTime:false\"`",
			"UpdatedAt *int64 `gorm:\"column:updated_at;autoUpdateTime:false\"`"},
		"handler.go": {"U0024price *string `json:\"$price\"`", "X_1 *string `json:\"_1\"`", "X_1_2 *string `json:\"x_1\"`",
			"ID_2 *int64 `json:\"id\"`", "Page_2 *int32 `json:\"page\"`", "U0024price: row.U0024price,",
			"X_1_2: row.X_1_2,", `req.X_1_2 = b.String("x_1")`, `req.Page_2 = b.Int("page")`},
		"service.go": {"row.X_1_2 = req.X_1_2", `db.SetIfNotNil(values, "x1", req.X_1_2)`, `db.SetIfNotNil(values, "id", req.ID_2)`,
			`q = db.EqIfPresent(q, "x1", req.X_1_2)`},
	} {
		flat := strings.Join(strings.Fields(code[file]), " ")
		for _, line := range lines {
			if !strings.Contains(flat, strings.Join(strings.Fields(line), " ")) {
				t.Errorf("%s 缺少 %s", file, line)
			}
		}
	}
	if testing.Short() {
		return
	}
	goBin, err := exec.LookPath("go")
	if err != nil {
		t.Skip("PATH 里没有 go")
	}
	dir, err := os.MkdirTemp("testdata", "fieldcheck-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	pkg := filepath.Join(dir, table.BusinessName)
	if err := os.MkdirAll(pkg, 0o755); err != nil {
		t.Fatal(err)
	}
	for name, text := range code {
		if err := os.WriteFile(filepath.Join(pkg, name), []byte(text), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if output, err := exec.Command(goBin, "vet", "./"+filepath.ToSlash(pkg)).CombinedOutput(); err != nil {
		t.Fatalf("go vet 失败：%v\n%s", err, output)
	}
}

// TestGoFieldsSameJavaField javaField 完全相同的两列（u1、x1 都是 fee）沿用同一个字段名，生成的 model 与 VO 里是两个
// Fee、编译失败，同 Java 生成的 DO 里两个 fee 字段编译失败；不生成 JSON 名重复、静默丢字段的代码（R1-GLM-01）。
func TestGoFieldsSameJavaField(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	table := fixtures[0].Table
	table.BusinessName = "samefield"
	columns := []model.CodegenColumn{
		fieldColumn("id", "id", "Long", true),
		fieldColumn("u1", "fee", "String", false),
		fieldColumn("x1", "fee", "String", false),
		fieldColumn("fee", "fee2", "String", false),
	}
	ctx, err := newGenContext("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{"u1": "Fee", "x1": "Fee", "fee": "Fee2"}
	for _, c := range ctx.Go.ModelColumns {
		if c.Go.Field != want[c.ColumnName] {
			t.Errorf("%s 字段 %s，应为 %s", c.ColumnName, c.Go.Field, want[c.ColumnName])
		}
	}
	files, err := execute("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	for _, file := range files {
		if filepath.Base(file.Path) != "model.go" {
			continue
		}
		flat := strings.Join(strings.Fields(file.Code), " ")
		for _, line := range []string{"Fee *string `gorm:\"column:u1\"`", "Fee *string `gorm:\"column:x1\"`"} {
			if !strings.Contains(flat, line) {
				t.Errorf("model.go 缺少 %s", line)
			}
		}
	}
}

// TestGoFieldsImplicitPrimary 没有标主键的字段时 id 列按主键生成（model 的 ID 本来就对应 id 列），请求与详情里都有它，
// 不再按重名略过。
func TestGoFieldsImplicitPrimary(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	table := fixtures[0].Table
	columns := []model.CodegenColumn{fieldColumn("id", "id", "Long", false), fieldColumn("name", "name", "String", false)}
	ctx, err := newGenContext("MYSQL", table, columns)
	if err != nil {
		t.Fatal(err)
	}
	if ctx.Go.PKField != "ID" || ctx.Go.PrimaryColumn != "id" || len(ctx.Go.ModelColumns) != 1 || len(ctx.Go.RespColumns) != 2 ||
		!ctx.Columns[0].Go.Primary {
		t.Fatalf("主键 %s %s，model %d 列、响应 %d 列", ctx.Go.PKField, ctx.Go.PrimaryColumn, len(ctx.Go.ModelColumns),
			len(ctx.Go.RespColumns))
	}
}
