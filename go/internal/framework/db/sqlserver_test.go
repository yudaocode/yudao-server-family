package db

import (
	"context"
	"database/sql"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/golang-sql/civil"
	gormsqlserver "gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

type sqlServerProbe struct {
	ID         int64     `gorm:"column:id;primaryKey"`
	Name       string    `gorm:"column:name"`
	Tags       string    `gorm:"column:tags"`
	CreateTime time.Time `gorm:"column:create_time"`
	Deleted    Bit       `gorm:"column:deleted"`
}

// 时间参数按服务端时区的墙上时间发送，行锁写成表提示。
func TestSQLServerStatements(t *testing.T) {
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	gdb, err := gorm.Open(newSQLServerDialector(gormsqlserver.Config{Conn: &sql.DB{}}, shanghai),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true, SkipDefaultTransaction: true})
	if err != nil {
		t.Fatal(err)
	}
	at := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	for strength, hint := range map[string]string{"UPDATE": "UPDLOCK", "SHARE": "REPEATABLEREAD"} {
		stmt := gdb.Table("probe").Where("create_time < ?", at).Clauses(clause.Locking{Strength: strength}).Find(&[]sqlServerProbe{}).Statement
		want := `SELECT * FROM "probe" WITH (` + hint + `, ROWLOCK) WHERE create_time < @p1`
		if got := strings.TrimSpace(stmt.SQL.String()); got != want {
			t.Errorf("%s\n得到 %s\n应为 %s", strength, got, want)
		}
		if want := civil.DateTimeOf(at.In(shanghai)); stmt.Vars[0] != want {
			t.Errorf("时间参数 %v，应为 %v", stmt.Vars[0], want)
		}
	}
	var result int
	lock := gdb.Raw("EXEC @result = sp_getapplock @Resource = ?, @LockTimeout = 0", "a").Scan(&result).Statement
	if got := lock.SQL.String(); got != "EXEC @result = sp_getapplock @Resource = @p1, @LockTimeout = 0" {
		t.Errorf("取锁语句 %s", got)
	}
}

func TestOpenSQLServerErrorsDoNotLeakCredentials(t *testing.T) {
	for _, rawURL := range []string{"sqlserver://sa:s3cret@127.0.0.1:1433", "sqlserver://sa:s3cret@/db", "sqlserver://sa:s3cret@127.0.0.1:1/db"} {
		if _, err := OpenSQLServer(rawURL, time.UTC, 1); err == nil || strings.Contains(err.Error(), "s3cret") {
			t.Errorf("%v", err)
		}
	}
}

// 真库：主键回填与显式主键、时间往返与比较、逗号列匹配、分批删除、JSON 数组列匹配、行锁。只在设置 YUDAO_TEST_SQLSERVER_URL
// 时运行，使用一张用完即删的表。
func TestSQLServerLive(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_SQLSERVER_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_SQLSERVER_URL")
	}
	shanghai, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	gdb, err := Open(rawURL, shanghai, 4)
	if err != nil {
		t.Fatal(err)
	}
	const table = "go_sqlserver_probe"
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	must(gdb.Exec("CREATE TABLE " + table + " (id bigint IDENTITY PRIMARY KEY, name nvarchar(50) NOT NULL, tags nvarchar(50) NOT NULL, " +
		"create_time datetime2 NOT NULL, deleted bit NOT NULL)").Error)
	t.Cleanup(func() { _ = gdb.Exec("DROP TABLE " + table).Error })

	at := time.Date(2026, 1, 1, 0, 0, 0, 123456700, time.UTC)
	row := &sqlServerProbe{Name: "芋道", Tags: "a,b", CreateTime: at}
	must(Insert(gdb, table, row))
	explicit := &sqlServerProbe{ID: 1000, Name: "b", Tags: "ab", CreateTime: at.Add(time.Hour)}
	must(Insert(gdb, table, explicit))
	if row.ID != 1 || explicit.ID != 1000 {
		t.Fatalf("主键 %d、%d", row.ID, explicit.ID)
	}
	var got sqlServerProbe
	must(gdb.Table(table).Where("create_time = ?", at).Take(&got).Error)
	if got.Name != "芋道" || !got.CreateTime.Equal(at) || bool(got.Deleted) {
		t.Errorf("读回 %+v", got)
	}
	var wall string
	must(gdb.Raw("SELECT CONVERT(varchar(19), create_time, 120) FROM "+table+" WHERE id = ?", row.ID).Scan(&wall).Error)
	if wall != "2026-01-01 08:00:00" {
		t.Errorf("库里的墙上时间 %s", wall)
	}
	var found []sqlServerProbe
	must(gdb.Table(table).Where(FindInSet(gdb, "tags"), "b").Order("id").Limit(10).Find(&found).Error)
	if len(found) != 1 || found[0].ID != row.ID {
		t.Errorf("逗号列匹配 %+v", found)
	}
	date, clock := "2026-01-01", "08:00:00.123456"
	for _, query := range []*gorm.DB{LikeDateIfPresent(gdb.Table(table), "create_time", &date), LikeDateTimeIfPresent(gdb.Table(table), "create_time", &clock)} {
		var count int64
		must(query.Where("id = ?", row.ID).Count(&count).Error)
		if count != 1 {
			t.Errorf("日期文本匹配 %d 行", count)
		}
	}

	// 元素在数组的开头、中间、末尾与唯一一个时都命中，相近的数字不命中
	for _, c := range []struct {
		tags string
		want int64
	}{{"[1]", 1}, {"[1,2]", 1}, {"[2,1,3]", 1}, {"[2,1]", 1}, {"[11,21]", 0}} {
		must(gdb.Table(table).Where("id = ?", row.ID).Update("tags", c.tags).Error)
		element := 1
		var count int64
		must(JSONArrayContainsIfPresent(gdb.Table(table), "tags", &element, false).Count(&count).Error)
		if count != c.want {
			t.Errorf("%s 匹配 %d 行，应为 %d", c.tags, count, c.want)
		}
	}

	// 行锁保持到事务结束：另一事务更新同一行会等待
	for _, strength := range []string{clause.LockingStrengthUpdate, clause.LockingStrengthShare} {
		must(gdb.Transaction(func(tx *gorm.DB) error {
			if err := tx.Table(table).Where("id = ?", row.ID).Clauses(clause.Locking{Strength: strength}).Take(&got).Error; err != nil {
				return err
			}
			ctx, cancel := context.WithTimeout(t.Context(), time.Second)
			defer cancel()
			if err := gdb.WithContext(ctx).Table(table).Where("id = ?", row.ID).Update("name", "x").Error; err == nil {
				t.Errorf("%s 没有锁住行", strength)
			}
			return nil
		}, ReadCommitted))
	}

	deleted, err := DeleteBatchByLessThan(t.Context(), gdb, table, "create_time", "2026-01-02 00:00:00", 1)
	must(err)
	if deleted != 1 {
		t.Errorf("分批删除 %d 行", deleted)
	}
	must(CheckColumns(t.Context(), gdb, map[string][]string{table: {"id", "deleted"}}))
	if err := CheckColumns(t.Context(), gdb, map[string][]string{table: {"missing"}}); err == nil {
		t.Error("缺列没有报错")
	}
}
