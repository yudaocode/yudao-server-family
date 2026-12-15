package codegen

import "testing"

// TestGoQueryDateColumns 生成分页查询里日期列的绑定与条件：DATE 照 pageReqVO.vm 的 `@Schema LocalDate`（BETWEEN 为
// `@Schema @DateTimeFormat LocalDate[]`），DATETIME 的 BETWEEN 为同样注解的 `LocalDateTime[]`（DateTimeRange，错误文案同
// 生成的 VO，不用手写模块的 TimeRange）；LIKE 按文本绑定，DATE、DATETIME 分别对显式格式化的列文本包含匹配。DATE 的
// 其它条件按日期文本绑定（db.LocalDateValue、BetweenLocalDateIfPresent，60afe45 之前直接传 time.Time）。
func TestGoQueryDateColumns(t *testing.T) {
	for _, c := range []struct {
		javaType, condition, bind, condition2 string
	}{
		{"LocalDate", "=", `b.LocalDate("birthDate")`, `q = db.EqIfPresent(q, "birth_date", db.LocalDateValue(req.BirthDate))`},
		{"LocalDate", "!=", `b.LocalDate("birthDate")`, `q = db.NeIfPresent(q, "birth_date", db.LocalDateValue(req.BirthDate))`},
		{"LocalDate", ">=", `b.LocalDate("birthDate")`, `q = db.CompareIfPresent(q, "birth_date", ">=", db.LocalDateValue(req.BirthDate))`},
		{"LocalDate", "BETWEEN", `b.LocalDateRange("birthDate")`, `q = db.BetweenLocalDateIfPresent(q, "birth_date", req.BirthDate[0], req.BirthDate[1])`},
		{"LocalDate", "LIKE", `b.String("birthDate")`, `q = db.LikeDateIfPresent(q, "birth_date", req.BirthDate)`},
		{"LocalDateTime", "BETWEEN", `b.DateTimeRange("birthDate")`, `q = db.BetweenIfPresent(q, "birth_date", req.BirthDate[0], req.BirthDate[1])`},
		{"Date", "BETWEEN", `b.DateRange("birthDate")`, `q = db.BetweenIfPresent(q, "birth_date", req.BirthDate[0], req.BirthDate[1])`},
		{"LocalDateTime", "=", `b.String("birthDate")`, `q = db.EqIfPresent(q, "birth_date", req.BirthDate)`},
		{"LocalDateTime", "LIKE", `b.String("birthDate")`, `q = db.LikeDateTimeIfPresent(q, "birth_date", req.BirthDate)`},
		{"Date", "LIKE", `b.String("birthDate")`, `q = db.LikeDateTimeIfPresent(q, "birth_date", req.BirthDate)`},
	} {
		column := &genColumn{ColumnName: "birth_date", JavaField: "birthDate", JavaType: c.javaType, ListOperationCondition: c.condition}
		_, bind, condition := goQuery(column, goColumn{Field: "BirthDate", Kind: goKind(c.javaType)})
		if bind != c.bind || condition != c.condition2 {
			t.Errorf("%s %s：%s / %s，应为 %s / %s", c.javaType, c.condition, bind, condition, c.bind, c.condition2)
		}
	}
}
