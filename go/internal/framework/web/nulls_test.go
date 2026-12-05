package web

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

type nullsTarget struct {
	Dropped []int64  `json:"dropped" nulls:"drop"`
	Flagged []int64  `json:"flagged" nulls:"FlaggedHasNull"`
	Strict  []string `json:"strict"`
	// FlaggedHasNull flagged 含 null 成员
	FlaggedHasNull bool `json:"-"`
}

func bindNulls(t *testing.T, body string) (*nullsTarget, error) {
	t.Helper()
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest(http.MethodPost, "/x", strings.NewReader(body))
	c.Request.Header.Set("Content-Type", "application/json")
	var target nullsTarget
	err := BindJSON(c, &target)
	return &target, err
}

// 集合里的 null 成员按字段标签处理；整个字段为 null 与空数组区分。
func TestBindJSONNullMembers(t *testing.T) {
	got, err := bindNulls(t, `{"dropped":[1,null,""],"flagged":[null,2,"3"],"strict":["","a"]}`)
	if err != nil {
		t.Fatal(err)
	}
	if len(got.Dropped) != 1 || len(got.Flagged) != 2 || !got.FlaggedHasNull || len(got.Strict) != 2 {
		t.Errorf("%+v", got)
	}
	// 同名成员以最后一个为准
	if got, err = bindNulls(t, `{"flagged":[null],"flagged":[1]}`); err != nil || got.FlaggedHasNull {
		t.Errorf("%+v %v", got, err)
	}
	if got, err = bindNulls(t, `{"flagged":[""]}`); err != nil || !got.FlaggedHasNull || got.Flagged == nil {
		t.Errorf("空串成员按 null：%+v %v", got, err)
	}
	if got, err = bindNulls(t, `{"flagged":null,"dropped":[]}`); err != nil || got.Flagged != nil || got.Dropped == nil {
		t.Errorf("null 与 []：%+v %v", got, err)
	}
	// 没有标签的集合含 null 成员：系统异常
	if _, err = bindNulls(t, `{"strict":["a",null]}`); err == nil || serviceMessage(err) != "" {
		t.Errorf("应为系统异常：%v", err)
	}
}
