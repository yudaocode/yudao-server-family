package db

import (
	"context"
	"math"
	"time"

	"gorm.io/gorm"
)

// DeleteBatchByLessThan SqlDialectUtils#deleteBatchByLessThan：MySQL `DELETE FROM 表 WHERE 列 < ? LIMIT ?`，PostgreSQL
// `DELETE FROM 表 WHERE id IN (SELECT id FROM 表 WHERE 列 < ? LIMIT ?)`，SQL Server 的子查询用 `SELECT TOP (?) id`；
// 物理删除、不看 deleted 与租户（清理任务标注 @TenantIgnore）。table、column 只能是代码里的常量；before 是
// 墙上日期时间文本（见 CleanCutoff）。
func DeleteBatchByLessThan(ctx context.Context, gdb *gorm.DB, table, column, before string, limit int) (int, error) {
	sql := "DELETE FROM " + table + " WHERE " + column + " < ? LIMIT ?"
	args := []any{before, limit}
	if IsPostgres(gdb) {
		sql = "DELETE FROM " + table + " WHERE id IN (SELECT id FROM " + table + " WHERE " + column + " < ? LIMIT ?)"
	} else if IsSQLServer(gdb) {
		sql = "DELETE FROM " + table + " WHERE id IN (SELECT TOP (?) id FROM " + table + " WHERE " + column + " < ?)"
		args = []any{limit, before}
	}
	result := gdb.WithContext(ctx).Exec(sql, args...)
	return int(result.RowsAffected), result.Error
}

// CleanBefore Java 各清理方法（cleanJobLog、cleanAccessLog、cleanErrorLog、cleanAccessToken、cleanRefreshToken）
// 的循环：删除 column 早于截止值（CleanCutoff）的行，每批 deleteLimit 行，一批不足 deleteLimit 时结束，
// 最多 Short.MAX_VALUE 批。截止值在开始时算一次，各批相同。
func CleanBefore(ctx context.Context, gdb *gorm.DB, table, column string, loc *time.Location, exceedDay, deleteLimit int) (int, error) {
	expireDate := CleanCutoff(time.Now(), loc, exceedDay)
	count := 0
	for range math.MaxInt16 {
		deleted, err := DeleteBatchByLessThan(ctx, gdb, table, column, expireDate, deleteLimit)
		if err != nil {
			return count, err
		}
		count += deleted
		if deleted < deleteLimit {
			break
		}
	}
	return count, nil
}

// CleanCutoff Java `LocalDateTime.now().minusDays(exceedDay)`：取 now 在 loc 的墙上日期时间，按日历减天数、
// 保留墙上时刻，不再经过 loc 的时区规则。夏令时跳过的时刻照样保留（Europe/Berlin 2026-03-30 02:30 减 1 天为
// 2026-03-29 02:30；time.AddDate 会规范化为 03:30），重复的时刻也不选偏移。结果按 Connector/J 发送
// LocalDateTime 的方式以墙上值文本交给 MySQL，与列的墙上值比较，精确到微秒（多余的位截去、末尾的 0 省略）。
func CleanCutoff(now time.Time, loc *time.Location, exceedDay int) string {
	wall := now.In(loc)
	year, month, day := wall.Date()
	cutoff := time.Date(year, month, day-exceedDay, wall.Hour(), wall.Minute(), wall.Second(), wall.Nanosecond(), time.UTC)
	return cutoff.Format("2006-01-02 15:04:05.999999")
}
