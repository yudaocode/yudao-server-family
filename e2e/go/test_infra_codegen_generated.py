"""代码生成预览出的 Go 后端在真库上运行，不只看编译。

经 HTTP 在本轮专用库导入、预览两张表（业务主键 inventory_no、普通主键 id，其余字段相同），把预览给出的 Go 文件原样放进
本仓库 go 模块的临时包（go/internal/infra/codegen/testdata/run-*，用例结束删除），再用 go test 驱动生成的 Service 连同一个
库：新增、查询、分页、修改、逻辑删除、批量删除，按服务时区 Asia/Shanghai 与 UTC 各跑一遍，并用生成的 RespVO 与 HTTP 框架
同一个 JSON 序列化（web.Marshal）取响应体。--db mysql、--db postgresql 各跑一次。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- do.vm 按 column.primaryKey 标 @TableId，PostgreSQL 上 IdType.INPUT + @KeySequence 取 `<表名>_seq`
- BaseDO.deleted 为 @TableLogic：插入时为 null，MyBatis-Plus 3.5.18.1 按 NOT_NULL 策略不写、取列默认值（MySQL bit(1)
  默认 b'0'，PostgreSQL int2 默认 0）；删除写 deleted = 1，查询带 deleted = 0
- LocalDate 字段的响应按 JavaTimeModule LocalDateSerializer 输出 [年,月,日]（固定 Java Spring MVC 在上海与 UTC 实跑
  `{"birthDate":[2000,1,2]}`，YudaoJacksonAutoConfiguration 只把 LocalDateTime 改成毫秒时间戳）；LocalDateTime 为毫秒时间戳
"""

import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from e2e_support import env, is_postgres, run_sql
from test_infra_codegen import api, detail, import_one, update_body
from test_system_admin import ok, tag

GO_MODULE = Path(__file__).resolve().parents[2] / "go"
RUN_ROOT = GO_MODULE / "internal" / "infra" / "codegen" / "testdata"

PROOF = r'''package PKG

import (
	"context"
	"encoding/json"
	"os"
	"reflect"
	"testing"
	"time"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
)

func TestGeneratedRuns(t *testing.T) {
	ctx := context.Background()
	ts := tenant.Of(1)
	operator := int64(1)
	for _, zone := range []string{"Asia/Shanghai", "UTC"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), loc, 1)
		if err != nil {
			t.Fatal(err)
		}
		s := NewService(gdb)
		name, enabled := "生成-"+zone, true
		birth := time.Date(2000, 1, 2, 0, 0, 0, 0, loc)
		happen := time.Date(2024, 5, 6, 7, 8, 9, 0, loc)
		id, err := s.CreateTYP(ctx, ts, &operator, &TYPSaveReqVO{Name: &name, Enabled: &enabled, BirthDate: &birth, HappenTime: &happen})
		if err != nil {
			t.Fatalf("%s 新增失败：%v", zone, err)
		}
		row, err := s.GetTYP(ctx, ts, id)
		if err != nil || row == nil || row.ID != id {
			t.Fatalf("%s 查询刚新增的 %d：%+v %v", zone, id, row, err)
		}
		detail := wire(t, RespOf(*row))
		want := map[string]any{"PKJSON": float64(id), "name": name, "enabled": true, "birthDate": []any{2000.0, 1.0, 2.0},
			"happenTime": float64(happen.UnixMilli()), "deleted": false}
		for key, value := range want {
			if !reflect.DeepEqual(detail[key], value) {
				t.Fatalf("%s 详情 %s = %#v，应为 %#v；%v", zone, key, detail[key], value, detail)
			}
		}
		page, err := s.GetTYPPage(ctx, ts, &TYPPageReqVO{Page: web.PageParam{PageNo: 1, PageSize: 10}})
		if err != nil {
			t.Fatal(err)
		}
		pageWire := wire(t, page)
		first := pageWire["list"].([]any)[0].(map[string]any)
		if first["PKJSON"] != float64(id) || !reflect.DeepEqual(first["birthDate"], want["birthDate"]) {
			t.Fatalf("%s 分页第一行：%v", zone, first)
		}
		renamed := name + "-改"
		if err := s.UpdateTYP(ctx, ts, &operator, &TYPSaveReqVO{PKFIELD: &id, Name: &renamed}); err != nil {
			t.Fatalf("%s 修改：%v", zone, err)
		}
		if row, err = s.GetTYP(ctx, ts, id); err != nil || row == nil || *row.Name != renamed || !*row.Enabled {
			t.Fatalf("%s 修改后：%+v %v", zone, row, err)
		}
		if err := s.DeleteTYP(ctx, ts, &operator, id); err != nil {
			t.Fatalf("%s 删除：%v", zone, err)
		}
		if row, err = s.GetTYP(ctx, ts, id); err != nil || row != nil {
			t.Fatalf("%s 删除后应查不到：%+v %v", zone, row, err)
		}
		var mark struct {
			Deleted db.Bit
			Updater string
		}
		if err := gdb.Raw("SELECT deleted, updater FROM "+Table+" WHERE PKCOLUMN = ?", id).Scan(&mark).Error; err != nil {
			t.Fatal(err)
		}
		if !bool(mark.Deleted) || mark.Updater != "1" {
			t.Fatalf("%s 逻辑删除后 deleted、updater：%+v", zone, mark)
		}
		other, err := s.CreateTYP(ctx, ts, &operator, &TYPSaveReqVO{Name: &name})
		if err != nil {
			t.Fatal(err)
		}
		if err := s.DeleteTYPList(ctx, ts, &operator, []int64{other}); err != nil {
			t.Fatal(err)
		}
		if row, err = s.GetTYP(ctx, ts, other); err != nil || row != nil {
			t.Fatalf("%s 批量删除后应查不到：%+v %v", zone, row, err)
		}
		t.Logf("EVIDENCE zone=%s id=%d other=%d detail=%s page=%s", zone, id, other, compact(t, detail), compact(t, first))
		sqlDB, _ := gdb.DB()
		_ = sqlDB.Close()
	}
}

func wire(t *testing.T, value any) map[string]any {
	body, err := web.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	var result map[string]any
	if err := json.Unmarshal(body, &result); err != nil {
		t.Fatal(err)
	}
	return result
}

func compact(t *testing.T, value map[string]any) string {
	body, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(body)
}
'''


def ddl(name, pk):
    """建表语句：主键列 pk，其余照根 SQL 的 BaseDO 与租户列（deleted 在 MySQL 为 bit(1)、PostgreSQL 为 int2）。"""
    if is_postgres():
        columns = [f"{pk} int8 NOT NULL", "name varchar(60) NOT NULL", "enabled bool NULL", "birth_date date NULL",
                   "happen_time timestamp NULL", "creator varchar(64) NULL DEFAULT ''",
                   "create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP", "updater varchar(64) NULL DEFAULT ''",
                   "update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP", "deleted int2 NOT NULL DEFAULT 0",
                   "tenant_id int8 NOT NULL DEFAULT 0", f"CONSTRAINT pk_{name} PRIMARY KEY ({pk})"]
        comments = {pk: "库存编号", "name": "名称", "enabled": "是否启用", "birth_date": "出生日期",
                    "happen_time": "发生时间", "creator": "创建者", "create_time": "创建时间", "updater": "更新者",
                    "update_time": "更新时间", "deleted": "是否删除", "tenant_id": "租户编号"}
        return (f"CREATE SEQUENCE {name}_seq START 405; CREATE TABLE {name} ({', '.join(columns)}); "
                f"COMMENT ON TABLE {name} IS '生成库存'; "
                + " ".join(f"COMMENT ON COLUMN {name}.{column} IS '{text}';" for column, text in comments.items()))
    return (f"CREATE TABLE {name} ({pk} bigint NOT NULL AUTO_INCREMENT COMMENT '库存编号', "
            "name varchar(60) NOT NULL COMMENT '名称', enabled bit(1) NULL COMMENT '是否启用', "
            "birth_date date NULL COMMENT '出生日期', happen_time datetime NULL COMMENT '发生时间', "
            "creator varchar(64) NULL DEFAULT '' COMMENT '创建者', "
            "create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间', "
            "updater varchar(64) NULL DEFAULT '' COMMENT '更新者', "
            "update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间', "
            "deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除', "
            "tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号', "
            f"PRIMARY KEY ({pk})) AUTO_INCREMENT = 405 COMMENT = '生成库存';")


def database_url():
    scheme = "postgres" if is_postgres() else "mysql"
    query = "?sslmode=disable" if is_postgres() else ""
    return (f"{scheme}://{env('E2E_DB_USER')}:{env('E2E_DB_PASSWORD')}@127.0.0.1:{env('E2E_DB_PORT')}/"
            f"{env('E2E_DB_NAME')}{query}")


def go_binary():
    return shutil.which("go") or next((path for path in ("/opt/homebrew/bin/go", "/usr/local/go/bin/go")
                                       if os.path.exists(path)), None)


@unittest.skipUnless(go_binary(), "没有 Go 工具链，无法编译生成的代码")
class GeneratedGoTest(unittest.TestCase):
    maxDiff = None

    def generate_and_run(self, pk):
        name = f"gen_inv_{pk}_{tag()}"
        run_sql(ddl(name, pk), rewrite=False)
        table_id = import_one(name)
        data = detail(table_id)
        self.assertEqual([column["columnName"] for column in data["columns"] if column["primaryKey"]], [pk])
        self.assertEqual(next(c["javaType"] for c in data["columns"] if c["columnName"] == "birth_date"), "LocalDate")
        # 响应里加上 deleted（BaseDO 字段默认不在响应里），核对读出的逻辑删除值
        body = update_body(data)
        for column in body["columns"]:
            if column["columnName"] == "deleted":
                column["listOperationResult"] = True
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        go_files = [entry for entry in preview["data"] if entry["filePath"].endswith(".go")]
        self.assertEqual(sorted(Path(entry["filePath"]).name for entry in go_files),
                         ["errorcode.go", "handler.go", "model.go", "service.go"])

        run_dir = RUN_ROOT / f"run-{tag()}"
        self.addCleanup(shutil.rmtree, run_dir, True)
        source = {Path(entry["filePath"]).name: entry["code"] for entry in go_files}
        package = re.search(r"^package (\w+)", source["service.go"], re.M)[1]
        struct = re.search(r"func \(s \*Service\) Create(\w+)\(", source["service.go"])[1]
        pk_field = "ID" if pk == "id" else "InventoryNo"
        self.assertIn(f'gorm:"column:{pk};primaryKey"', source["model.go"])
        target = run_dir / package
        target.mkdir(parents=True)
        for file_name, code in source.items():
            (target / file_name).write_text(code, encoding="utf-8")
        proof = (PROOF.replace("PKG", package).replace("TYP", struct).replace("PKFIELD", pk_field)
                 .replace("PKCOLUMN", pk).replace("PKJSON", "id" if pk == "id" else "inventoryNo"))
        (target / "generated_run_test.go").write_text(proof, encoding="utf-8")

        go_env = {key: value for key, value in os.environ.items() if key != "GOROOT"}
        go_env.update(GOTOOLCHAIN="local", GOFLAGS="-mod=readonly -buildvcs=false", CODEGEN_RUN_DB=database_url(),
                      PATH=os.path.dirname(go_binary()) + os.pathsep + os.environ.get("PATH", ""))
        result = subprocess.run([go_binary(), "test", "-count=1", "-v", "-run", "TestGeneratedRuns",
                                 "./" + target.relative_to(GO_MODULE).as_posix()],
                                cwd=GO_MODULE, env=go_env, capture_output=True, text=True, timeout=600)
        output = (result.stdout + result.stderr).replace(env("E2E_DB_PASSWORD"), "***")
        self.assertEqual(result.returncode, 0, output)
        for line in output.splitlines():
            if "EVIDENCE" in line:
                print(f"[evidence] {pk} {line.strip()}", file=sys.stderr)
        rows = run_sql(f"SELECT {pk}, deleted + 0, updater FROM {name} ORDER BY {pk};")
        self.assertEqual(len(rows), 4)
        self.assertEqual([(row[1], row[2]) for row in rows], [("1", "1")] * 4)
        if is_postgres():
            self.assertEqual([row[0] for row in rows], ["405", "406", "407", "408"])
        print(f"[evidence] {pk} rows={rows}", file=sys.stderr)

    def test_business_primary_key(self):
        self.generate_and_run("inventory_no")

    def test_id_primary_key(self):
        self.generate_and_run("id")


if __name__ == "__main__":
    unittest.main()
