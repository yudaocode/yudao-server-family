package codegen

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"yudao-server-family/go/internal/infra/model"
)

type fixtureCase struct {
	Name    string                `json:"name"`
	DbType  string                `json:"dbType"`
	Table   model.CodegenTable    `json:"table"`
	Columns []model.CodegenColumn `json:"columns"`
}

type goldenCase struct {
	Case  string      `json:"case"`
	Error bool        `json:"error"`
	Files [][2]string `json:"files"`
}

func loadFixtures(t *testing.T) ([]fixtureCase, map[string]goldenCase) {
	t.Helper()
	var fixtures struct {
		Cases []fixtureCase `json:"cases"`
	}
	var golden struct {
		Cases []goldenCase `json:"cases"`
	}
	for path, dst := range map[string]any{"testdata/fixtures.json": &fixtures, "testdata/golden.json": &golden} {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		if err := json.Unmarshal(data, dst); err != nil {
			t.Fatal(path, err)
		}
	}
	byName := map[string]goldenCase{}
	for _, item := range golden.Cases {
		byName[item.Case] = item
	}
	if len(fixtures.Cases) != len(golden.Cases) || len(fixtures.Cases) < 50 {
		t.Fatalf("夹具 %d 个、基准 %d 个", len(fixtures.Cases), len(golden.Cases))
	}
	return fixtures.Cases, byName
}

func dbTypeOf(c fixtureCase) string {
	if c.DbType == "" {
		return "MYSQL"
	}
	return c.DbType
}

// TestExecuteMatchesJava sql/sql.sql 与 Vue3 Element Plus 的三个文件与 Java 实跑逐字节一致（SHA-256），Java 报错的
// 夹具 Go 同样报错。夹具与基准的生成见 testdata/golden.json 的 source。
func TestExecuteMatchesJava(t *testing.T) {
	fixtures, golden := loadFixtures(t)
	compared := 0
	for _, c := range fixtures {
		t.Run(c.Name, func(t *testing.T) {
			want := golden[c.Name]
			files, err := execute(dbTypeOf(c), c.Table, c.Columns)
			if want.Error {
				if err == nil {
					t.Fatal("Java 报错，Go 没有报错")
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			var got [][2]string
			for _, file := range files {
				if dump := os.Getenv("CODEGEN_DUMP"); dump != "" {
					target := filepath.Join(dump, c.Name, file.Path)
					_ = os.MkdirAll(filepath.Dir(target), 0o755)
					_ = os.WriteFile(target, []byte(file.Code), 0o644)
				}
				if file.Path == "sql/sql.sql" || strings.HasPrefix(file.Path, "yudao-ui-") {
					sum := sha256.Sum256([]byte(file.Code))
					got = append(got, [2]string{file.Path, hex.EncodeToString(sum[:])})
				}
			}
			if len(got) != len(want.Files) {
				t.Fatalf("文件 %v，Java %v", got, want.Files)
			}
			for i := range got {
				if got[i] != want.Files[i] {
					t.Errorf("第 %d 个文件 %v，Java %v", i, got[i], want.Files[i])
				}
			}
			compared += len(got)
		})
	}
	if compared < 200 {
		t.Fatalf("只对照了 %d 个文件", compared)
	}
}

// TestUnsupportedTemplates 首版之外的前端类型与模板类型。
func TestUnsupportedTemplates(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	base := fixtures[0]
	for _, item := range []struct{ frontType, templateType int32 }{{10, 1}, {40, 1}, {20, 11}, {20, 12}} {
		table := base.Table
		table.FrontType, table.TemplateType = item.frontType, item.templateType
		if _, err := execute("MYSQL", table, base.Columns); err != errUnsupportedTemplate {
			t.Errorf("%v: %v", item, err)
		}
	}
}

// TestGeneratedGoCompiles 每个夹具生成的 Go 代码能通过 go vet（含编译）。生成到本包 testdata 下的临时目录（位于
// 模块内才能引用 internal 包），结束后删除。
func TestGeneratedGoCompiles(t *testing.T) {
	if testing.Short() {
		t.Skip("-short 时跳过编译检查")
	}
	goBin, err := exec.LookPath("go")
	if err != nil {
		t.Skip("PATH 里没有 go")
	}
	fixtures, golden := loadFixtures(t)
	dir, err := os.MkdirTemp("testdata", "gencheck-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	count := 0
	for index, c := range fixtures {
		if golden[c.Name].Error {
			continue
		}
		files, err := execute(dbTypeOf(c), c.Table, c.Columns)
		if err != nil {
			t.Fatal(c.Name, err)
		}
		pkg := filepath.Join(dir, fmt.Sprintf("c%02d", index), c.Table.BusinessName)
		if err := os.MkdirAll(pkg, 0o755); err != nil {
			t.Fatal(err)
		}
		for _, file := range files {
			if strings.HasSuffix(file.Path, ".go") {
				if err := os.WriteFile(filepath.Join(pkg, filepath.Base(file.Path)), []byte(file.Code), 0o644); err != nil {
					t.Fatal(err)
				}
				count++
			}
		}
	}
	if count < 4*50 {
		t.Fatalf("只生成了 %d 个 Go 文件", count)
	}
	cmd := exec.Command(goBin, "vet", "./"+filepath.ToSlash(dir)+"/...")
	if output, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("go vet 失败：%v\n%s", err, output)
	}
}

func TestGobbleDirectiveLines(t *testing.T) {
	source := "a\n  <%if .X%>\n  b\n<%end%>  \n  <%/* 注释 */%>\n <%.Y%>\n<%$v := 1%><%range .Z%>\n"
	want := "a\n<%if .X%>  b\n<%end%><%/* 注释 */%> <%.Y%>\n<%$v := 1%><%range .Z%>"
	if got := gobbleDirectiveLines(source, "<%", "%>"); got != want {
		t.Fatalf("%q", got)
	}
}

// TestVben2MatchesJava 逐字节核对 Java 9be291b CodegenProbe 的 one 夹具和四份 Vben2 输出。
func TestVben2MatchesJava(t *testing.T) {
	fixtures, _ := loadFixtures(t)
	base := fixtures[0]
	base.Table.FrontType = frontTypeVben2
	files, err := execute(base.DbType, base.Table, base.Columns)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{
		"yudao-ui-admin-vben/src/views/infra/demo01contact/demo01Contact.data.ts":  "a0b2204a3828011c4f5e89f759959ce71d726a3172394456506e80eb7ae05ba4",
		"yudao-ui-admin-vben/src/views/infra/demo01contact/index.vue":              "103839952bd98db0006f3a17dae839170e2ddb12adae719995efbb2513246bf2",
		"yudao-ui-admin-vben/src/views/infra/demo01contact/Demo01ContactModal.vue": "eb6c48583e17ea36d60db69336ecbf6170bc07fa0ff0f64091d59d379fd39e1c",
		"yudao-ui-admin-vben/src/api/infra/demo01contact/index.ts":                 "818bd3e88de3f81f6fd9bfdde22d058a2c24d34145721dbade9960f4acf5089f",
	}
	if len(files) != len(serverTemplates)+len(want) {
		t.Fatalf("生成的文件数 %d 不符", len(files))
	}
	for _, file := range files[len(serverTemplates):] {
		if got := fmt.Sprintf("%x", sha256.Sum256([]byte(file.Code))); got != want[file.Path] {
			t.Errorf("%s: 得到 %s，应为 %s", file.Path, got, want[file.Path])
		}
	}
}
