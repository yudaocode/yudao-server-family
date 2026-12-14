package web

import (
	"testing"
	"time"
)

func TestLocalDateMarshal(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		value time.Time
		want  string
	}{
		// PostgreSQL DATE：pgx 读成 UTC 零点；MySQL DATE：按连接时区读成零点。都取本身的年月日
		{time.Date(2000, 1, 2, 0, 0, 0, 0, time.UTC), "[2000,1,2]"},
		{time.Date(2000, 1, 2, 0, 0, 0, 0, shanghai), "[2000,1,2]"},
		{time.Date(2024, 12, 31, 0, 0, 0, 0, time.UTC), "[2024,12,31]"},
		{time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC), "[1,1,1]"},
	} {
		got, err := Marshal(struct {
			BirthDate *LocalDate `json:"birthDate"`
		}{LocalDatePtr(&c.value)})
		if err != nil {
			t.Fatal(err)
		}
		if string(got) != `{"birthDate":`+c.want+`}` {
			t.Errorf("%v: %s，应为 %s", c.value, got, c.want)
		}
	}
	got, err := Marshal(struct {
		BirthDate *LocalDate `json:"birthDate"`
	}{LocalDatePtr(nil)})
	if err != nil || string(got) != `{"birthDate":null}` {
		t.Fatalf("null：%s %v", got, err)
	}
}
