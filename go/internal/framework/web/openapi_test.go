package web

import (
	"encoding/json"
	"net/http"
	"regexp"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

type openAPIRow struct {
	ID       Long         `json:"id"`
	Children []openAPIRow `json:"children"`
}

type openAPISaveReq struct {
	RowsRaw json.RawMessage `json:"rows"`
	Rows    []*openAPIRow   `json:"-"`
	Extra   json.RawMessage `json:"extra"`
}

// 先保留原文的嵌套字段按解析后的类型描述，没有对应字段的仍为任意 JSON。
func TestOpenAPINestedRaw(t *testing.T) {
	doc := NewOpenAPI()
	doc.Add(http.MethodPost, "/save", PermitAll, JSONBody[openAPISaveReq]())
	raw, err := json.Marshal(doc.schemas["web.openAPISaveReq"])
	if err != nil {
		t.Fatal(err)
	}
	want := `{"properties":{"extra":{},"rows":{"items":{"$ref":"#/components/schemas/web.openAPIRow"},"type":"array"}},"type":"object"}`
	if string(raw) != want {
		t.Fatalf("结构：%s", raw)
	}
}

// 泛型分页结果的组件名合法，文档中的每个 $ref 都能找到组件。
func TestOpenAPIGenericSchema(t *testing.T) {
	doc := NewOpenAPI()
	doc.Add(http.MethodGet, "/page", PermitAll, Result[PageResult[openAPIRow]]())
	doc.Add(http.MethodGet, "/list", PermitAll, Result[[]*openAPIRow]())
	if _, ok := doc.schemas["web.PageResult_web.openAPIRow"]; !ok || len(doc.schemas) != 2 {
		t.Fatalf("组件：%v", doc.schemas)
	}
	raw, err := json.Marshal(gin.H{"paths": doc.paths, "schemas": doc.schemas})
	if err != nil {
		t.Fatal(err)
	}
	refs := regexp.MustCompile(`"\$ref":"([^"]+)"`).FindAllStringSubmatch(string(raw), -1)
	if len(refs) != 4 {
		t.Fatalf("引用：%v", refs)
	}
	for _, ref := range refs {
		name, ok := strings.CutPrefix(ref[1], "#/components/schemas/")
		if !ok || !regexp.MustCompile(`^[A-Za-z0-9._-]+$`).MatchString(name) || doc.schemas[name] == nil {
			t.Errorf("引用不可解析：%s", ref[1])
		}
	}
}
