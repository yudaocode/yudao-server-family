package job

import (
	"context"
	"slices"
	"testing"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db/dbtest"
)

// 集群模式保存任务：OceanBase 上先占行锁再查重、写库。
func TestClusterSaveLocksOceanBaseRow(t *testing.T) {
	fake := &dbtest.OceanBase{}
	s := clusterService(fake.Open(t), "demoJob")
	var before []string
	if err := s.saveTransaction(context.Background(), func(*gorm.DB) error {
		before = fake.Statements()
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	want := []string{"INSERT INTO infra_job (id, name, status, handler_name, cron_expression) VALUES (?, '0', '0', '0', '0')",
		"DELETE FROM infra_job WHERE id = ?"}
	if !slices.Equal(before, want) {
		t.Fatalf("写库前执行了 %q，应为 %q", before, want)
	}
}
