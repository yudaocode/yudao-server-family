"""代码生成预览出的 Go 后端在真库上运行，不只看编译。

经 HTTP 在本轮专用库导入、预览两张表（业务主键 inventory_no、普通主键 id，其余字段相同），把预览给出的 Go 文件原样放进
本仓库 go 模块的临时包（go/internal/infra/codegen/testdata/run-*，用例结束删除），再用 go test 驱动生成的 Service 连同一个
库：新增、查询、分页、修改、逻辑删除、批量删除，按服务时区 Asia/Shanghai 与 UTC 各跑一遍，并用生成的 RespVO 与 HTTP 框架
同一个 JSON 序列化（web.Marshal）取响应体。另把生成的 handler 登记到回环 HTTP 监听（认证用同库 System 的
SecurityBackend 与真实登录的管理员令牌），上海、UTC、零点拨快的 Havana、Beirut 与零点拨回的 Hebron 五个时区下经 HTTP
新增、修改、详情、删除，核对 LocalDate 请求：详情返回的 [年,月,日]（含把详情原样提交回去）、原有的日期字符串、null 与
空数组，零点跳变那天直接 SQL 读回写库的日期。--db mysql、--db postgresql 各跑一次。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- do.vm 按 column.primaryKey 标 @TableId，PostgreSQL 上 IdType.INPUT + @KeySequence 取 `<表名>_seq`
- BaseDO.deleted 为 @TableLogic：插入时为 null，MyBatis-Plus 3.5.18.1 按 NOT_NULL 策略不写、取列默认值（MySQL bit(1)
  默认 b'0'，PostgreSQL int2 默认 0）；删除写 deleted = 1，查询带 deleted = 0。列没有默认值时同样不写：NOT NULL 拒绝
  插入，允许 NULL 时新行为 NULL、查不到
- LocalDate 字段的响应按 JavaTimeModule LocalDateSerializer 输出 [年,月,日]（固定 Java Spring MVC 在上海与 UTC 实跑
  `{"birthDate":[2000,1,2]}`，YudaoJacksonAutoConfiguration 只把 LocalDateTime 改成毫秒时间戳）；LocalDateTime 为毫秒时间戳
- 新增请求里的编号：serviceImpl.vm 单表的 create 为 BeanUtils.toBean + mapper.insert、没有事务，DO 的 @TableId 在 MySQL
  适配为 AUTO（正数照写；负数照写后 Connector/J 回填生成键越界、按系统异常且行保留，同部门等手写创建的实跑），PostgreSQL
  为 INPUT + @KeySequence（取序列值覆盖请求编号）
- LocalDate 请求按 LocalDateDeserializer：[2000,1,2] 与 "2000-01-02" 都绑定为 2000-01-02、null 为 null（固定 Java Spring MVC
  在上海与 UTC 实跑）；空数组为 null；["2000","1","2"]、[2000,1,2,3] 为 MismatchedInputException，GlobalExceptionHandler
  返回 400「请求参数类型错误:birthDate」；[2000,2,30] 为 JsonMappingException、按系统异常（Jackson 2.21.4 探针）
- LocalDate 字符串照 LocalDateDeserializer 的字符串分支（同一探针的 DESER 行）：去掉首尾空白、空白为 null，带 T 的取日期
  （带 Z 的不换时区），不合法为 InvalidFormatException → 400「请求参数类型错误:{去掉空白后的原文}」；JSON 整数 Java 为
  纪元日，Go 保留毫秒时间戳（已登记的差异），取服务时区的那一天
"""

import io
import os
import re
import shutil
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path

from e2e_support import env, is_postgres, request, root_admin, run_sql
from test_auth_login import bearer
from test_infra_codegen import api, detail, import_one, update_body
from test_system_admin import ok, root_token, tag

GO_MODULE = Path(__file__).resolve().parents[2] / "go"
RUN_ROOT = GO_MODULE / "internal" / "infra" / "codegen" / "testdata"

PROOF = r'''package PKG

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/db"
	yredis "yudao-server-family/go/internal/framework/redis"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system"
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
		web.SetTimeZone(loc) // 同 app.Run：请求绑定与连接池用同一个服务时区
		s := NewService(gdb)
		name := "生成-" + zone
		happen := time.Date(2024, 5, 6, 7, 8, 9, 0, loc)
		// 请求按 HTTP 的绑定规则解析（生成的请求类型改动时这里不用跟着改）
		var create TYPSaveReqVO
		if err := web.DecodeJSON([]byte(fmt.Sprintf(`{"name":%q,"enabled":true,"birthDate":"2000-01-02","happenTime":%d}`,
			name, happen.UnixMilli())), &create); err != nil {
			t.Fatal(err)
		}
		id, err := s.CreateTYP(ctx, ts, &operator, &create)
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

// TestGeneratedHTTP 生成的 handler 登记到回环 HTTP 监听上（认证用同库 System 的 SecurityBackend 与真实登录的管理员
// 令牌），按五种服务时区各跑一遍（上海、UTC，零点拨快的 America/Havana、Asia/Beirut，零点拨回的 Asia/Hebron）：LocalDate
// 请求接受详情返回的
// [年,月,日]（含把详情原样提交回去）、原有的日期字符串，null 与空数组为 null（修改时不改这一列）；新增与修改收到首个元素
// 不是整数、合法三项后多一项为 400（Java MismatchedInputException），不存在的日期 [2000,2,30] 为系统异常
// （JsonMappingException），修改失败时不写库；零点拨快的那天写库仍是这一天；Hebron 2021-10-29 零点出现两次，绑定取较早的
// +03:00（同 Java），四种写法写库都是这一天，两个时刻直接经驱动写入读回也都是这一天（修订只改时刻、不改写入的日期）。
func TestGeneratedHTTP(t *testing.T) {
	gin.SetMode(gin.TestMode)
	ctx := context.Background()
	rc, err := yredis.Open(ctx, os.Getenv("E2E_SERVER_REDIS_URL"))
	if err != nil {
		t.Fatal(err)
	}
	defer rc.Close()
	saved := web.TimeZone()
	defer web.SetTimeZone(saved)
	// 零点拨快的时区与日子（当地 00:00 直接到 01:00），以及零点拨回、零点出现两次的 Asia/Hebron 2021-10-29
	dstDays := map[string]string{"America/Havana": "2024-03-10", "Asia/Beirut": "2024-03-31", "Asia/Hebron": "2021-10-29"}
	for _, zone := range []string{"Asia/Shanghai", "UTC", "America/Havana", "Asia/Beirut", "Asia/Hebron"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		web.SetTimeZone(loc)
		gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), loc, 4)
		if err != nil {
			t.Fatal(err)
		}
		module := system.New(gdb, rc, nil, system.Config{}, system.InfraAPI{})
		router := gin.New()
		router.Use(web.Authenticate(module.SecurityBackend()))
		NewHandler(NewService(gdb)).Register(web.NewRouteGroup(router.Group("/admin-api")))
		server := httptest.NewServer(router)
		paths := map[string]string{}
		for _, route := range router.Routes() {
			paths[path.Base(route.Path)] = route.Path
		}
		call := func(method, op, query string, body any) map[string]any {
			var payload []byte
			if body != nil {
				if payload, err = json.Marshal(body); err != nil {
					t.Fatal(err)
				}
			}
			req, err := http.NewRequest(method, server.URL+paths[op]+query, bytes.NewReader(payload))
			if err != nil {
				t.Fatal(err)
			}
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("Authorization", "Bearer "+os.Getenv("CODEGEN_RUN_TOKEN"))
			req.Header.Set("tenant-id", os.Getenv("CODEGEN_RUN_TENANT"))
			res, err := server.Client().Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer res.Body.Close()
			raw, _ := io.ReadAll(res.Body)
			var result map[string]any
			if res.StatusCode != http.StatusOK || json.Unmarshal(raw, &result) != nil {
				t.Fatalf("%s %s %s：%d %s", zone, method, op, res.StatusCode, raw)
			}
			t.Logf("EVIDENCE http zone=%s %s %s%s %s => %s", zone, method, op, query, payload, raw)
			return result
		}
		okData := func(result map[string]any) any {
			if result["code"] != float64(0) {
				t.Fatalf("%s 应成功：%v", zone, result)
			}
			return result["data"]
		}
		detail := func(id any) map[string]any {
			return okData(call(http.MethodGet, "get", fmt.Sprintf("?id=%v", id), nil)).(map[string]any)
		}
		checkBirth := func(id any, want any, step string) map[string]any {
			got := detail(id)
			if !reflect.DeepEqual(got["birthDate"], want) {
				t.Fatalf("%s %s：birthDate = %#v，应为 %#v；%v", zone, step, got["birthDate"], want, got)
			}
			return got
		}
		name := "HTTP-" + zone
		happen := time.Date(2024, 5, 6, 7, 8, 9, 0, loc).UnixMilli()
		jan2, mar4 := []any{2000.0, 1.0, 2.0}, []any{2000.0, 3.0, 4.0}
		form := func(birth any, id any) map[string]any {
			body := map[string]any{"name": name, "enabled": true, "birthDate": birth}
			if id != nil {
				body["PKJSON"] = id
			}
			return body
		}
		created := []any{}
		first := okData(call(http.MethodPost, "create", "", map[string]any{"name": name, "enabled": true,
			"birthDate": []int{2000, 1, 2}, "happenTime": happen}))
		created = append(created, first)
		if got := checkBirth(first, jan2, "数组新增"); got["happenTime"] != float64(happen) {
			t.Fatalf("%s happenTime：%v", zone, got)
		}
		okData(call(http.MethodPut, "update", "", form("2000-03-04", first)))
		checkBirth(first, mar4, "字符串修改")
		okData(call(http.MethodPut, "update", "", form([]int{2000, 1, 2}, first)))
		echoed := checkBirth(first, jan2, "数组修改")
		okData(call(http.MethodPut, "update", "", echoed)) // 详情原样提交回去
		checkBirth(first, jan2, "详情回传")
		okData(call(http.MethodPut, "update", "", form(nil, first)))
		checkBirth(first, jan2, "null 修改不改")
		okData(call(http.MethodPut, "update", "", form([]int{}, first)))
		checkBirth(first, jan2, "空数组修改不改")
		// 标量照 LocalDateDeserializer 的字符串分支（json_localdate_test.go 逐条对照 Java 探针）：去掉首尾空白；第 11 个
		// 字符是 T 的取日期，带 Z 的直接取文本里的日期、不换时区（修订前上海时区的 23:00Z 存成次日）；JSON 整数按毫秒
		// 时间戳取服务时区的那一天（Java 为纪元日，已登记的差异）
		millis := int64(946742400000)
		y, m, d := time.UnixMilli(millis).In(loc).Date()
		for _, c := range []struct {
			birth any
			want  any
		}{{"2000-01-02", jan2}, {nil, nil}, {[]int{}, nil}, {"2000-01-02T23:00:00Z", jan2},
			{" 2000-01-02T10:20:30. ", jan2}, {"\t2000-01-02\n", jan2}, {"   ", nil}, {"+02000-01-02", jan2},
			{millis, []any{float64(y), float64(m), float64(d)}}} {
			id := okData(call(http.MethodPost, "create", "", form(c.birth, nil)))
			created = append(created, id)
			checkBirth(id, c.want, fmt.Sprintf("新增 %v", c.birth))
		}
		// 错误分类照 Jackson 异常类型（Java 探针行号见 json_localdate_test.go）：首个元素不是整数、合法三项后多一项为
		// MismatchedInputException → 400「请求参数类型错误:birthDate」；日期不存在为 JsonMappingException → 系统异常
		for _, c := range []struct {
			birth any
			code  float64
			msg   string
		}{
			{[]any{"2000", "1", "2"}, 400, "请求参数类型错误:birthDate"},
			{[]int{2000, 1, 2, 3}, 400, "请求参数类型错误:birthDate"},
			{[]int{2000, 2, 30}, 500, "系统异常"},
			// 字符串不合法：InvalidFormatException → 400「请求参数类型错误:{去掉空白后的原文}」（修订前日期不存在为系统
			// 异常，整数串与带空格的时刻被接受）
			{"2000-02-30", 400, "请求参数类型错误:2000-02-30"},
			{" 946742400000 ", 400, "请求参数类型错误:946742400000"},
			{"2000-01-02 00:00:00", 400, "请求参数类型错误:2000-01-02 00:00:00"},
			{"2000-01-02T00:00:00+08:00", 400, "请求参数类型错误:2000-01-02T00:00:00+08:00"},
			// 带符号年份不合法同为 400（r17 修订前为系统异常）；合法的 Java 接受，Go 按系统异常（已登记的差异）
			{"-0001-13-01", 400, "请求参数类型错误:-0001-13-01"},
			{" -0000-01-01 ", 400, "请求参数类型错误:-0000-01-01"},
			{"+2000-01-01", 400, "请求参数类型错误:+2000-01-01"},
			{"+1000000000-01-01", 400, "请求参数类型错误:+1000000000-01-01"},
			{"-0004-02-29", 500, "系统异常"},
		} {
			for _, op := range []struct {
				method, name string
				id           any
			}{{http.MethodPost, "create", nil}, {http.MethodPut, "update", first}} {
				bad := call(op.method, op.name, "", form(c.birth, op.id))
				if bad["code"] != c.code || bad["msg"] != c.msg {
					t.Fatalf("%s %s %v：%v，应为 %v「%s」", zone, op.name, c.birth, bad, c.code, c.msg)
				}
			}
			checkBirth(first, jan2, fmt.Sprintf("错误的修改 %v 不写库", c.birth))
		}
		// 零点拨快的日子：字符串、数组、带 T 的字符串与当天的毫秒时间戳都写成这一天（r17 修订前 Havana 的前三种为系统
		// 异常、毫秒时间戳写成前一天）。直接 SQL 读列的文本核对写库；详情 GET 在 PostgreSQL 与 Beirut 读回这一天，MySQL
		// 驱动按服务时区的零点读 DATE（time.Date），Havana 这天零点不存在、归一化到前一晚，读回前一天（已登记的驱动边界）
		if day, ok := dstDays[zone]; ok {
			date, _ := time.Parse(time.DateOnly, day)
			year, month, dom := date.Date()
			noon := time.Date(year, month, dom, 12, 0, 0, 0, loc).UnixMilli()
			readBack := []any{float64(year), float64(month), float64(dom)}
			stored := "SELECT DATE_FORMAT(birth_date, '%Y-%m-%d') FROM " + Table + " WHERE PKCOLUMN = ?"
			if db.IsPostgres(gdb) {
				stored = "SELECT to_char(birth_date, 'YYYY-MM-DD') FROM " + Table + " WHERE PKCOLUMN = ?"
			} else if zone == "America/Havana" {
				prev := date.AddDate(0, 0, -1)
				readBack = []any{float64(prev.Year()), float64(prev.Month()), float64(prev.Day())}
			}
			for _, birth := range []any{day, []int{year, int(month), dom}, day + "T00:30:00", noon} {
				id := okData(call(http.MethodPost, "create", "", form(birth, nil)))
				created = append(created, id)
				var text string
				if err := gdb.Raw(stored, int64(id.(float64))).Scan(&text).Error; err != nil || text != day {
					t.Fatalf("%s 新增 %v：库里 birth_date = %q，应为 %s；%v", zone, birth, text, day, err)
				}
				got := checkBirth(id, readBack, fmt.Sprintf("零点拨快 %v", birth))
				t.Logf("EVIDENCE dst zone=%s birth=%v stored=%s detail=%v", zone, birth, text, got["birthDate"])
			}
			if zone == "Asia/Hebron" {
				// 零点的两个时刻（Java atStartOfDay 的 +03:00、e642dfc 由 time.Date 得到的 +02:00）经驱动写 DATE 列，读回的
				// 文本都是这一天：修订只改时刻，不改写入的日期
				id := created[len(created)-1]
				for _, at := range []time.Time{time.Date(2021, 10, 28, 21, 0, 0, 0, time.UTC).In(loc),
					time.Date(2021, 10, 28, 22, 0, 0, 0, time.UTC).In(loc)} {
					var text string
					if err := gdb.Exec("UPDATE "+Table+" SET birth_date = ? WHERE PKCOLUMN = ?", at, int64(id.(float64))).Error; err != nil {
						t.Fatal(err)
					}
					if err := gdb.Raw(stored, int64(id.(float64))).Scan(&text).Error; err != nil || text != day {
						t.Fatalf("%s 写入 %s：库里 birth_date = %q，应为 %s；%v", zone, at.Format(time.RFC3339), text, day, err)
					}
					t.Logf("EVIDENCE overlap zone=%s instant=%s stored=%s", zone, at.Format(time.RFC3339), text)
				}
			}
		}
		for _, id := range created {
			okData(call(http.MethodDelete, "delete", fmt.Sprintf("?id=%v", id), nil))
		}
		server.Close()
		sqlDB, _ := gdb.DB()
		_ = sqlDB.Close()
	}
}

// TestGeneratedExplicitID 新增请求里的编号（Java BeanUtils.toBean 带进 DO、mapper.insert、没有事务；@TableId 在 MySQL
// 适配为 AUTO，PostgreSQL 为 INPUT + @KeySequence）：MySQL 正数照写，负数照写后按系统异常、行保留（Connector/J 回填生成键
// 越界），同一负数再建为主键冲突；PostgreSQL 一律取序列值，请求里的编号不生效。
func TestGeneratedExplicitID(t *testing.T) {
	ctx := context.Background()
	ts := tenant.Of(1)
	operator := int64(1)
	gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), time.UTC, 2)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		sqlDB, _ := gdb.DB()
		_ = sqlDB.Close()
	}()
	s := NewService(gdb)
	name := "显式编号"
	create := func(id int64) (int64, error) {
		return s.CreateTYP(ctx, ts, &operator, &TYPSaveReqVO{PKFIELD: &id, Name: &name})
	}
	count := func(id int64) int64 {
		var n int64
		if err := gdb.Raw("SELECT COUNT(*) FROM "+Table+" WHERE PKCOLUMN = ?", id).Scan(&n).Error; err != nil {
			t.Fatal(err)
		}
		return n
	}
	const positive, negative = int64(900001), int64(-900001)
	if db.IsPostgres(gdb) {
		for _, id := range []int64{positive, negative} {
			got, err := create(id)
			if err != nil || got <= 0 || got == id || count(id) != 0 || count(got) != 1 {
				t.Fatalf("PostgreSQL 编号 %d 应取序列值：%d %v", id, got, err)
			}
			t.Logf("EVIDENCE explicit-id request=%d stored=%d", id, got)
			if err := s.DeleteTYP(ctx, ts, &operator, got); err != nil {
				t.Fatal(err)
			}
		}
		return
	}
	got, err := create(positive)
	if err != nil || got != positive || count(positive) != 1 {
		t.Fatalf("正数编号应照写：%d %v", got, err)
	}
	if err := s.DeleteTYP(ctx, ts, &operator, positive); err != nil {
		t.Fatal(err)
	}
	_, err = create(negative)
	if err == nil || !strings.Contains(err.Error(), "outside of valid range for type java.lang.Long") || count(negative) != 1 {
		t.Fatalf("负数编号应照写后按系统异常、行保留：%v，行数 %d", err, count(negative))
	}
	t.Logf("EVIDENCE explicit-id negative=%d error=%q rows=%d", negative, err.Error(), count(negative))
	if _, err = create(negative); err == nil || count(negative) != 1 {
		t.Fatalf("同一负数再建应为主键冲突：%v，行数 %d", err, count(negative))
	}
	if err := s.DeleteTYP(ctx, ts, &operator, negative); err != nil {
		t.Fatal(err)
	}
}

// TestGeneratedDeletedWithoutDefault 生成模型新增不写 deleted、取列默认值（同 MyBatis-Plus 插入时为 null 的 deleted 按
// NOT_NULL 策略不写）的支持边界：列为 NOT NULL 且没有默认值时新增被数据库拒绝（MySQL 严格模式 1364、PostgreSQL 23502），
// 允许 NULL 且没有默认值时新行为 NULL、查询带 deleted = 0 查不到；Java 的 INSERT 同样不写这一列，结果相同。结束时删掉
// 这些行并恢复列定义（NOT NULL、默认 0）。
func TestGeneratedDeletedWithoutDefault(t *testing.T) {
	ctx := context.Background()
	ts := tenant.Of(1)
	operator := int64(1)
	gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), time.UTC, 1)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		sqlDB, _ := gdb.DB()
		_ = sqlDB.Close()
	}()
	exec := func(sql string) {
		if err := gdb.Exec(sql).Error; err != nil {
			t.Fatalf("%s：%v", sql, err)
		}
	}
	postgres := db.IsPostgres(gdb)
	notNullNoDefault, nullableNoDefault := []string{"ALTER TABLE " + Table + " MODIFY deleted bit(1) NOT NULL"},
		[]string{"ALTER TABLE " + Table + " MODIFY deleted bit(1) NULL"}
	restore := []string{"ALTER TABLE " + Table + " MODIFY deleted bit(1) NOT NULL DEFAULT b'0'"}
	if postgres {
		notNullNoDefault = []string{"ALTER TABLE " + Table + " ALTER COLUMN deleted DROP DEFAULT"}
		nullableNoDefault = []string{"ALTER TABLE " + Table + " ALTER COLUMN deleted DROP NOT NULL"}
		restore = []string{"ALTER TABLE " + Table + " ALTER COLUMN deleted SET DEFAULT 0",
			"ALTER TABLE " + Table + " ALTER COLUMN deleted SET NOT NULL"}
	}
	s := NewService(gdb)
	name := "无默认值"
	for _, sql := range notNullNoDefault {
		exec(sql)
	}
	_, err = s.CreateTYP(ctx, ts, &operator, &TYPSaveReqVO{Name: &name})
	if err == nil || !(strings.Contains(err.Error(), "1364") || strings.Contains(err.Error(), "23502")) {
		t.Fatalf("NOT NULL 无默认值时新增应被拒绝：%v", err)
	}
	t.Logf("EVIDENCE deleted-not-null-no-default error=%q", err.Error())
	for _, sql := range nullableNoDefault {
		exec(sql)
	}
	id, err := s.CreateTYP(ctx, ts, &operator, &TYPSaveReqVO{Name: &name})
	if err != nil {
		t.Fatalf("允许 NULL 时新增应成功：%v", err)
	}
	var nulls int64
	if err := gdb.Raw("SELECT COUNT(*) FROM "+Table+" WHERE PKCOLUMN = ? AND deleted IS NULL", id).Scan(&nulls).Error; err != nil {
		t.Fatal(err)
	}
	row, err := s.GetTYP(ctx, ts, id)
	if err != nil || row != nil || nulls != 1 {
		t.Fatalf("允许 NULL 时新行 deleted 为 NULL、按编号查不到：NULL 行 %d，%+v %v", nulls, row, err)
	}
	page, err := s.GetTYPPage(ctx, ts, &TYPPageReqVO{Page: web.PageParam{PageNo: 1, PageSize: 100}})
	if err != nil {
		t.Fatal(err)
	}
	for _, item := range page.List {
		if item.PKFIELD == web.Long(id) {
			t.Fatalf("deleted 为 NULL 的行不应出现在分页里：%v", item)
		}
	}
	t.Logf("EVIDENCE deleted-nullable-no-default id=%d deleted=NULL get=nil page-total=%d", id, page.Total)
	exec(fmt.Sprintf("DELETE FROM %s WHERE PKCOLUMN = %d", Table, id))
	for _, sql := range restore {
		exec(sql)
	}
}

// TestGeneratedDateQuery 分页查询的 DATE 条件（导入后把 birth_date 的查询条件改成 CODEGEN_DATE_CONDITION，=、BETWEEN 或 LIKE）：
// 生成的 handler 登记到回环 HTTP 监听（同 TestGeneratedHTTP），两个服务时区下经 HTTP 新增 2000-01-02 两行、2000-01-03 与
// 没有日期各一行，另一个租户直接写库一行 2000-01-02，再按名称（LIKE）与日期分页。期望照 Java pageReqVO.vm：= 为不带注解的
// LocalDate，只认 yyyy-MM-dd；BETWEEN 为带 @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") 的 LocalDate[]，接受纯日期与
// 带空格的日期时间、取日期，拒绝 T；mapper 的 betweenIfPresent 只有一端时为 >= 或 <=，按 id 倒序。业务码与文案对照固定
// Java 实跑（web/testdata/date_query_java_probe.tsv，r18 起为真实生成 VO 的注解：单个字段与 name[i] 的目标类型带 @Schema）；
// BETWEEN 另核对 DATETIME 列 happenTime（@Schema @DateTimeFormat LocalDateTime[]）的三种错误文案。LIKE：pageReqVO.vm
// 仍为 LocalDate、mapper 的 likeIfPresent 只收 String，固定 Java 生成的代码编译不过，没有 Java 结果；Go 按文本绑定，
// DATE 列对 yyyy-MM-dd、DATETIME 列（happen_time 为 6 位小数，三行的小数为 .123456、.100000、.000000）对到微秒的
// yyyy-MM-dd HH:mm:ss.ffffff 做包含匹配，两个时区下 MySQL、PostgreSQL 结果相同；PostgreSQL 在 UTC 那一轮把会话改成
// DateStyle 'SQL, DMY'（单连接池，同一会话里 CAST 为 02/01/2000），结果不变（r18 之前 CAST 文本随会话变化、.100000 只在
// MySQL 命中）。60afe45 起时区加 America/Havana、Asia/Hebron，每个时区另用名称 DD{i} 新增跳变日 D（Havana 2024-03-10
// 零点拨快、Hebron 2021-10-29 零点出现两次，其余 2024-03-10）两行与 D-1 一行：= 与 BETWEEN 的各种写法只返回当天的行
// （固定 Java 两库 JDBC [406,405]；修订前 Havana MySQL 为空、PostgreSQL 只返回前一天），BETWEEN 另核对 happenTime 的
// ISO 尾点 `DT12:00:00.` 命中 12:00 那行、空格分隔的尾点 400。r23 起时区加 Pacific/Apia（整天跳过的 2011-12-30 直接写库，
// = 与 BETWEEN 照样只返回这一天），= 与 BETWEEN 另在每个时区直接写库零年（MySQL 0000-01-01，PostgreSQL 0001-01-01 BC）
// 与公元 1 年各一行，`0000-01-01` 的各种写法只返回零年那行（92acd26 的 PostgreSQL 为系统异常）。
func TestGeneratedDateQuery(t *testing.T) {
	condition := os.Getenv("CODEGEN_DATE_CONDITION")
	if condition == "" {
		t.Skip("没有指定 CODEGEN_DATE_CONDITION")
	}
	gin.SetMode(gin.TestMode)
	ctx := context.Background()
	rc, err := yredis.Open(ctx, os.Getenv("E2E_SERVER_REDIS_URL"))
	if err != nil {
		t.Fatal(err)
	}
	defer rc.Close()
	saved := web.TimeZone()
	defer web.SetTimeZone(saved)
	mismatch := func(source, required, property, target, value string) string {
		return fmt.Sprintf("请求参数不正确:Failed to convert property value of type '%s' to required type '%s' for property '%s'; "+
			"Failed to convert from type [java.lang.String] to type [%s] for value [%s]", source, required, property, target, value)
	}
	query := func(pairs ...string) string {
		parts := make([]string, 0, len(pairs)/2)
		for i := 0; i+1 < len(pairs); i += 2 {
			parts = append(parts, url.QueryEscape(pairs[i])+"="+url.QueryEscape(pairs[i+1]))
		}
		return strings.Join(parts, "&")
	}
	// 跳变日（60afe45 复验）：America/Havana 2024-03-10 零点拨快到 01:00，Asia/Hebron 2021-10-29 01:00 拨回零点，
	// Pacific/Apia 整天跳过 2011-12-30（r23 起，这一天经 HTTP 新增为系统异常，直接写库）
	transition := map[string]string{"America/Havana": "2024-03-10", "Asia/Hebron": "2021-10-29", "Pacific/Apia": "2011-12-30"}
	var tenant int64
	if _, err := fmt.Sscan(os.Getenv("CODEGEN_RUN_TENANT"), &tenant); err != nil {
		t.Fatal(err)
	}
	for zoneIndex, zone := range []string{"Asia/Shanghai", "UTC", "America/Havana", "Asia/Hebron", "Pacific/Apia"} {
		loc, err := time.LoadLocation(zone)
		if err != nil {
			t.Fatal(err)
		}
		web.SetTimeZone(loc)
		// PostgreSQL 的 UTC 一轮：单连接池、会话改成非 ISO 的 DateStyle，LIKE 的结果应与 ISO 会话相同
		nonISO := condition == "LIKE" && strings.HasPrefix(os.Getenv("CODEGEN_RUN_DB"), "postgres") && zone == "UTC"
		conns := 4
		if nonISO {
			conns = 1
		}
		gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), loc, conns)
		if err != nil {
			t.Fatal(err)
		}
		if nonISO {
			var style, text string
			if err := gdb.Exec("SET DateStyle = 'SQL, DMY'").Error; err != nil {
				t.Fatal(err)
			}
			if err := gdb.Raw("SELECT current_setting('DateStyle'), CAST(DATE '2000-01-02' AS TEXT)").Row().Scan(&style, &text); err != nil ||
				style != "SQL, DMY" || text != "02/01/2000" {
				t.Fatalf("非 ISO 会话没有生效：%q %q %v", style, text, err)
			}
			t.Logf("EVIDENCE date-query zone=%s DateStyle=%s CAST=%s", zone, style, text)
		}
		// 管理员令牌由服务端按上海时区写 expires_time（墙上时间，有效期 30 分钟），Apia（+13）的连接读出来早了 5 小时、
		// 已过期（令牌校验以数据库为准，返回 401）：这一轮把它延后一天，本轮结束时改回（中途失败时只是多有效一天）
		shiftToken := func(sign string) {
			if err := gdb.Exec("UPDATE system_oauth2_access_token SET expires_time = expires_time "+sign+" INTERVAL '1' DAY "+
				"WHERE access_token = ?", os.Getenv("CODEGEN_RUN_TOKEN")).Error; err != nil {
				t.Fatal(err)
			}
		}
		if zone == "Pacific/Apia" {
			shiftToken("+")
		}
		module := system.New(gdb, rc, nil, system.Config{}, system.InfraAPI{})
		router := gin.New()
		router.Use(web.Authenticate(module.SecurityBackend()))
		NewHandler(NewService(gdb)).Register(web.NewRouteGroup(router.Group("/admin-api")))
		server := httptest.NewServer(router)
		paths := map[string]string{}
		for _, route := range router.Routes() {
			paths[path.Base(route.Path)] = route.Path
		}
		call := func(method, op, rawQuery string, body any) map[string]any {
			var payload []byte
			if body != nil {
				if payload, err = json.Marshal(body); err != nil {
					t.Fatal(err)
				}
			}
			req, err := http.NewRequest(method, server.URL+paths[op]+rawQuery, bytes.NewReader(payload))
			if err != nil {
				t.Fatal(err)
			}
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("Authorization", "Bearer "+os.Getenv("CODEGEN_RUN_TOKEN"))
			req.Header.Set("tenant-id", os.Getenv("CODEGEN_RUN_TENANT"))
			res, err := server.Client().Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer res.Body.Close()
			raw, _ := io.ReadAll(res.Body)
			var result map[string]any
			if res.StatusCode != http.StatusOK || json.Unmarshal(raw, &result) != nil {
				t.Fatalf("%s %s %s：%d %s", zone, method, op, res.StatusCode, raw)
			}
			t.Logf("EVIDENCE date-query zone=%s condition=%s %s %s%s %s => %s", zone, condition, method, op, rawQuery, payload, raw)
			return result
		}
		name := fmt.Sprintf("DQ%d", zoneIndex)
		var own []any
		for _, birth := range []any{"2000-01-02", "2000-01-02", "2000-01-03", nil} {
			res := call(http.MethodPost, "create", "", map[string]any{"name": name, "enabled": true, "birthDate": birth})
			if res["code"] != float64(0) {
				t.Fatalf("%s 新增 %v：%v", zone, birth, res)
			}
			own = append(own, res["data"])
		}
		other := 101 + zoneIndex // 另一个租户的同名同日期行，不能出现在结果里
		if err := gdb.Exec("INSERT INTO "+Table+" (PKCOLUMN, name, birth_date, tenant_id) VALUES (?, ?, ?, ?)",
			other, name, "2000-01-02", 999999).Error; err != nil {
			t.Fatal(err)
		}
		jan2, jan3, all := []any{own[1], own[0]}, []any{own[2]}, []any{own[3], own[2], own[1], own[0]}
		if condition == "LIKE" {
			for i, at := range []string{"2000-01-02 12:00:00.123456", "2000-01-02 12:00:00.100000", "2000-01-03 12:00:00.000000"} {
				if err := gdb.Exec("UPDATE "+Table+" SET happen_time = ? WHERE PKCOLUMN = ?", at, own[i]).Error; err != nil {
					t.Fatal(err)
				}
			}
		}
		schema := "@io.swagger.v3.oas.annotations.media.Schema "
		format := "@org.springframework.format.annotation.DateTimeFormat "
		type dateCase struct {
			query string
			want  []any
			msg   string
		}
		var cases []dateCase
		if condition == "=" {
			eq := func(value string) string {
				return mismatch("java.lang.String", "java.time.LocalDate", "birthDate", schema+"java.time.LocalDate", value)
			}
			cases = []dateCase{
				{query("birthDate", "2000-01-02"), jan2, ""},
				{query("birthDate", "2000-01-02 12:00:00"), nil, eq("2000-01-02 12:00:00")},
				{query("birthDate", "2000-01-02T12:00:00"), nil, eq("2000-01-02T12:00:00")},
				{query("birthDate", "2000-01-03"), jan3, ""},
				{query("birthDate", ""), all, ""},
				{query("birthDate", "bad", "birthDate", "2000-01-02"), nil,
					mismatch("java.lang.String[]", "java.time.LocalDate", "birthDate", schema+"java.time.LocalDate", "bad")},
				// + 加 5 位以上的 1–9999 年即这一年（Java 实跑）：+02000-01-02 同 2000-01-02
				{query("birthDate", "+02000-01-02"), jan2, ""},
			}
		} else if condition == "LIKE" {
			cases = []dateCase{
				{query("birthDate", "2000-01-02"), jan2, ""},
				{query("birthDate", "01-03"), jan3, ""},
				{query("birthDate", "2000-01"), []any{own[2], own[1], own[0]}, ""},
				{query("birthDate", "1999"), []any{}, ""},
				{query("birthDate", "02/01/2000"), []any{}, ""},
				{query("birthDate", " "), all, ""},
				{query("birthDate", ""), all, ""},
				{query("happenTime", "2000-01-02 12:00:00"), jan2, ""},
				{query("happenTime", ".123456"), []any{own[0]}, ""},
				{query("happenTime", ".1"), jan2, ""},
				{query("happenTime", ".100000"), []any{own[1]}, ""},
				{query("happenTime", "12:00:00.000000"), []any{own[2]}, ""},
				{query("happenTime", "2000-01-02T12:00:00"), []any{}, ""},
				{query("happenTime", "02/01/2000 12:00:00"), []any{}, ""},
				{query("happenTime", ""), all, ""},
			}
		} else {
			cases = []dateCase{
				{query("birthDate", "2000-01-02,2000-01-02"), jan2, ""},
				{query("birthDate", "2000-01-02 00:00:00,2000-01-02 23:59:59"), jan2, ""},
				{query("birthDate", "2000-01-02T00:00:00,2000-01-02T23:59:59"), nil, mismatch("java.lang.String",
					"java.time.LocalDate[]", "birthDate", "java.time.LocalDate", "2000-01-02T00:00:00,2000-01-02T23:59:59")},
				{query("birthDate[0]", "2000-01-02 00:00:00", "birthDate[1]", "2000-01-02 23:59:59"), jan2, ""},
				{query("birthDate[0]", "2000-01-02T00:00:00"), nil, mismatch("java.lang.String", "java.time.LocalDate", "birthDate[0]",
					schema+format+"java.time.LocalDate", "2000-01-02T00:00:00")},
				{query("birthDate", "2000-01-02", "birthDate", "2000-01-03"), []any{own[2], own[1], own[0]}, ""},
				// 多个同名值有一个失败：Spring 回退为不带注解的逐元素转换，报其中第一个失败的值（Java 探针 Go r17 追加的行）
				{query("birthDate", "2000-01-02", "birthDate", "bad"), nil, mismatch("java.lang.String[]",
					"java.time.LocalDate[]", "birthDate", "java.time.LocalDate", "bad")},
				{query("birthDate", "2000-01-02 00:00:00", "birthDate", "bad"), nil, mismatch("java.lang.String[]",
					"java.time.LocalDate[]", "birthDate", "java.time.LocalDate", "2000-01-02 00:00:00")},
				{query("birthDate", "2000-01-03"), jan3, ""},
				{query("birthDate", ",2000-01-02"), jan2, ""},
				{query("birthDate", ""), all, ""},
				// DATETIME 列 happenTime 的 BETWEEN（生成的 @Schema @DateTimeFormat LocalDateTime[]）：三种写法的错误文案同
				// Java 实跑的 BETWEEN_DT 行（r18 之前用手写模块的 TimeRange，一律报 String[] 与 @DateTimeFormat 的单个元素）
				{query("happenTime", "2000-01-02 12:00:00,bad"), nil, mismatch("java.lang.String", "java.time.LocalDateTime[]",
					"happenTime", "java.time.LocalDateTime", "2000-01-02 12:00:00,bad")},
				{query("happenTime", "2000-01-02 12:00:00", "happenTime", "bad"), nil, mismatch("java.lang.String[]",
					"java.time.LocalDateTime[]", "happenTime", "java.time.LocalDateTime", "2000-01-02 12:00:00")},
				{query("happenTime[1]", "bad"), nil, mismatch("java.lang.String", "java.time.LocalDateTime", "happenTime[1]",
					schema+format+"java.time.LocalDateTime", "bad")},
			}
		}
		check := func(rowName string, cases []dateCase) {
			for _, c := range cases {
				res := call(http.MethodGet, "page", "?"+query("pageNo", "1", "pageSize", "10", "name", rowName)+"&"+c.query, nil)
				// 逐条报告（Errorf），一次运行看到全部不符的写法
				if c.msg != "" {
					if res["code"] != float64(400) || res["msg"] != c.msg {
						t.Errorf("%s %s：%v，应为 400「%s」", zone, c.query, res, c.msg)
					}
					continue
				}
				if res["code"] != float64(0) {
					t.Errorf("%s %s 应成功：%v", zone, c.query, res)
					continue
				}
				data := res["data"].(map[string]any)
				got := []any{}
				for _, item := range data["list"].([]any) {
					got = append(got, item.(map[string]any)["PKJSON"])
				}
				if !reflect.DeepEqual(got, c.want) || data["total"] != float64(len(c.want)) {
					t.Errorf("%s %s：编号 %v（total %v），应为 %v", zone, c.query, got, data["total"], c.want)
				}
			}
		}
		check(name, cases)

		// 跳变日 D 两行、前一天一行（另一个名称）：60afe45 之前 Havana 的 D 解析成前一晚 23:00，MySQL 按日期时间文本比
		// DATE 列为空，PostgreSQL 取前一天、只返回 D-1 那行；固定 Java（MyBatis 3.5.19 LocalDateTypeHandler 按日期绑定）
		// 两库都是 D 的两行。Hebron 的 D 零点出现两次，作对照
		day := transition[zone]
		if day == "" {
			day = "2024-03-10"
		}
		parsedDay, _ := time.Parse(time.DateOnly, day)
		prev := parsedDay.AddDate(0, 0, -1).Format(time.DateOnly)
		dayName := fmt.Sprintf("DD%d", zoneIndex) // 名称按 LIKE 匹配，不与 DQ 前缀重叠
		// 直接写库的行：本租户、编号从 800000 + 时区序号 × 100 起（MySQL 自增从 405 起、每个时区经 HTTP 只建 7 行，
		// PostgreSQL 取序列，都不会撞上）；dateSQL 为日期字面量
		seeded := 0
		seed := func(rowName, dateSQL string) any {
			id := 800000 + zoneIndex*100 + seeded
			seeded++
			if err := gdb.Exec("INSERT INTO "+Table+" (PKCOLUMN, name, birth_date, tenant_id) VALUES (?, ?, "+dateSQL+", ?)",
				id, rowName, tenant).Error; err != nil {
				t.Fatal(err)
			}
			return float64(id)
		}
		var shift []any
		for _, birth := range []string{day, day, prev} {
			if zone == "Pacific/Apia" {
				// 服务时区里没有 2011-12-30，请求体新增报系统异常（go/AGENTS.md 第 13 节），查询照样是这一天
				shift = append(shift, seed(dayName, "'"+birth+"'"))
				continue
			}
			res := call(http.MethodPost, "create", "", map[string]any{"name": dayName, "enabled": true, "birthDate": birth})
			if res["code"] != float64(0) {
				t.Fatalf("%s 新增 %v：%v", zone, birth, res)
			}
			shift = append(shift, res["data"])
		}
		own = append(own, shift...)
		onDay, before := []any{shift[1], shift[0]}, []any{shift[2]}
		var dayCases []dateCase
		switch {
		case condition == "=" || condition == "LIKE":
			dayCases = []dateCase{{query("birthDate", day), onDay, ""}, {query("birthDate", prev), before, ""}}
		case zone == "Pacific/Apia":
			// DATETIME 的整天跳过没有修订（DATE 的查询取日不用于 DATETIME），只核对 DATE 列
			dayCases = []dateCase{
				{query("birthDate", day+","+day), onDay, ""},
				{query("birthDate", prev+","+day), []any{shift[2], shift[1], shift[0]}, ""},
				{query("birthDate[0]", day), onDay, ""},
				{query("birthDate[1]", prev), before, ""},
				{query("birthDate", day+" 00:00:00,"+day+" 23:59:59"), onDay, ""},
			}
		default:
			// DATETIME 尾点：ISO 回退的秒后只有小数点 Java 接受（整秒），空格分隔的同一写法两边都 400
			if err := gdb.Exec("UPDATE "+Table+" SET happen_time = ? WHERE PKCOLUMN = ?", day+" 12:00:00", shift[0]).Error; err != nil {
				t.Fatal(err)
			}
			dayCases = []dateCase{
				{query("birthDate", day+","+day), onDay, ""},
				{query("birthDate", prev+","+day), []any{shift[2], shift[1], shift[0]}, ""},
				{query("birthDate[0]", day), onDay, ""},
				{query("birthDate[1]", prev), before, ""},
				{query("birthDate", day+" 00:00:00,"+day+" 23:59:59"), onDay, ""},
				{query("happenTime", day+"T12:00:00.,"+day+"T12:00:00."), []any{shift[0]}, ""},
				{query("happenTime", day+" 12:00:00.,"+day+" 12:00:00."), nil, mismatch("java.lang.String",
					"java.time.LocalDateTime[]", "happenTime", "java.time.LocalDateTime", day+" 12:00:00.,"+day+" 12:00:00.")},
			}
		}
		check(dayName, dayCases)

		// 零年（r23，92acd26 复核 P2）：Java 的 LocalDate 有 0 年（`0000-01-01` 即公元前 1 年 1 月 1 日），固定 Java 两库
		// JDBC 都命中这一行。MySQL 的 DATE 照写 0000-01-01；PostgreSQL 没有 0 年，同一天是 0001-01-01 BC，绑定按纪年写
		// （db.LocalDate；92acd26 写 0000-01-01，PostgreSQL 为系统异常）。公元 1 年作对照
		if condition == "=" || condition == "BETWEEN" {
			zeroName := fmt.Sprintf("DZ%d", zoneIndex)
			zeroSQL := "'0000-01-01'"
			if db.IsPostgres(gdb) {
				zeroSQL = "'0001-01-01 BC'"
			}
			zero := seed(zeroName, zeroSQL)
			one := seed(zeroName, "'0001-01-01'")
			own = append(own, zero, one)
			zeroCases := []dateCase{{query("birthDate", "0000-01-01"), []any{zero}, ""}, {query("birthDate", "0001-01-01"), []any{one}, ""}}
			if condition == "BETWEEN" {
				zeroCases = []dateCase{
					{query("birthDate", "0000-01-01,0000-01-01"), []any{zero}, ""},
					{query("birthDate", "0001-01-01,0001-01-01"), []any{one}, ""},
					{query("birthDate", "0000-01-01,0001-01-01"), []any{one, zero}, ""},
					{query("birthDate[1]", "0000-01-01"), []any{zero}, ""},
					{query("birthDate[0]", "0000-01-01"), []any{one, zero}, ""},
					{query("birthDate", "0000-01-01 00:00:00,0000-01-01 23:59:59"), []any{zero}, ""},
				}
			}
			check(zeroName, zeroCases)
		}
		for _, id := range own {
			if res := call(http.MethodDelete, "delete", fmt.Sprintf("?id=%v", id), nil); res["code"] != float64(0) {
				t.Fatalf("%s 删除 %v：%v", zone, id, res)
			}
		}
		if zone == "Pacific/Apia" {
			shiftToken("-")
		}
		server.Close()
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


FIELD_PROOF = r'''package PKG

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path"
	"reflect"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/db"
	yredis "yudao-server-family/go/internal/framework/redis"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system"
)

// TestGeneratedFieldNames 管理端保存的属性名（$price、_1、x_1、普通的 id、page、createdAt）经下载的 ZIP 编译后，经 HTTP
// 新增、修改与详情读回：每个 JSON 名都在、值都写进对应的列，修改只改非 null 的字段，createdAt 不被 gorm 自动填时间。
func TestGeneratedFieldNames(t *testing.T) {
	gin.SetMode(gin.TestMode)
	ctx := context.Background()
	saved := web.TimeZone()
	defer web.SetTimeZone(saved)
	web.SetTimeZone(time.UTC)
	gdb, err := db.Open(os.Getenv("CODEGEN_RUN_DB"), time.UTC, 4)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		sqlDB, _ := gdb.DB()
		_ = sqlDB.Close()
	}()
	rc, err := yredis.Open(ctx, os.Getenv("E2E_SERVER_REDIS_URL"))
	if err != nil {
		t.Fatal(err)
	}
	defer rc.Close()
	module := system.New(gdb, rc, nil, system.Config{}, system.InfraAPI{})
	router := gin.New()
	router.Use(web.Authenticate(module.SecurityBackend()))
	NewHandler(NewService(gdb)).Register(web.NewRouteGroup(router.Group("/admin-api")))
	server := httptest.NewServer(router)
	defer server.Close()
	paths := map[string]string{}
	for _, route := range router.Routes() {
		paths[path.Base(route.Path)] = route.Path
	}
	call := func(method, op, query string, body any) any {
		var payload []byte
		if body != nil {
			if payload, err = json.Marshal(body); err != nil {
				t.Fatal(err)
			}
		}
		req, err := http.NewRequest(method, server.URL+paths[op]+query, bytes.NewReader(payload))
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+os.Getenv("CODEGEN_RUN_TOKEN"))
		req.Header.Set("tenant-id", os.Getenv("CODEGEN_RUN_TENANT"))
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		raw, _ := io.ReadAll(res.Body)
		t.Logf("EVIDENCE field-names %s %s%s %s => %d %s", method, op, query, payload, res.StatusCode, raw)
		var result map[string]any
		if res.StatusCode != http.StatusOK || json.Unmarshal(raw, &result) != nil || result["code"] != float64(0) {
			t.Fatalf("%s %s：%d %s", method, op, res.StatusCode, raw)
		}
		return result["data"]
	}
	check := func(id any, want map[string]any, step string) {
		got := call(http.MethodGet, "get", fmt.Sprintf("?id=%v", id), nil).(map[string]any)
		for key, value := range want {
			if actual, ok := got[key]; !ok || !reflect.DeepEqual(actual, value) {
				t.Fatalf("%s：详情 %q = %#v（存在 %v），应为 %#v；%v", step, key, actual, ok, value, got)
			}
		}
	}
	id := call(http.MethodPost, "create", "", map[string]any{"name": "字段名", "$price": "p-1", "_1": "u-1", "x_1": "x-1",
		"id": 7001, "page": 3, "createdAt": nil})
	check(id, map[string]any{"inventoryNo": id, "name": "字段名", "$price": "p-1", "_1": "u-1", "x_1": "x-1",
		"id": float64(7001), "page": float64(3), "createdAt": nil}, "新增")
	at := time.Date(2024, 5, 6, 7, 8, 9, 0, time.UTC).UnixMilli()
	call(http.MethodPut, "update", "", map[string]any{"inventoryNo": id, "name": "字段名-改", "$price": "p-2", "x_1": "x-2",
		"id": 7002, "page": 4, "createdAt": at})
	check(id, map[string]any{"inventoryNo": id, "name": "字段名-改", "$price": "p-2", "_1": "u-1", "x_1": "x-2",
		"id": float64(7002), "page": float64(4), "createdAt": float64(at)}, "修改")
	// 分页按第二个重名映射的列（x_1）与 page 过滤
	page := call(http.MethodGet, "page", "?pageNo=1&pageSize=10&x_1=x-2&page=4", nil).(map[string]any)
	list := page["list"].([]any)
	if len(list) != 1 || list[0].(map[string]any)["inventoryNo"] != id {
		t.Fatalf("分页 x_1=x-2&page=4：%v", page)
	}
	if empty := call(http.MethodGet, "page", "?pageNo=1&pageSize=10&x_1=x-1", nil).(map[string]any); empty["total"] != float64(0) {
		t.Fatalf("分页 x_1=x-1 应为空：%v", empty)
	}
	fmt.Printf("FIELD_ROW_ID=%v\n", id)
}
'''


def field_ddl(name):
    """属性名用例的表：业务主键 inventory_no，普通列 price、u1、x1、id、page、created_at（属性名在管理端改）。"""
    own = [("price", "varchar(60)", "价格"), ("u1", "varchar(60)", "下划线"), ("x1", "varchar(60)", "同名映射"),
           ("id", "bigint", "外部编号"), ("page", "int", "页码"), ("created_at", "datetime", "外部创建时间")]
    if is_postgres():
        pg_kind = {"bigint": "int8", "int": "int4", "datetime": "timestamp"}
        columns = (["inventory_no int8 NOT NULL", "name varchar(60) NOT NULL"]
                   + [f"{column} {pg_kind.get(kind, kind)} NULL" for column, kind, _ in own]
                   + ["creator varchar(64) NULL DEFAULT ''", "create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP",
                      "updater varchar(64) NULL DEFAULT ''", "update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP",
                      "deleted int2 NOT NULL DEFAULT 0", "tenant_id int8 NOT NULL DEFAULT 0",
                      f"CONSTRAINT pk_{name} PRIMARY KEY (inventory_no)"])
        comments = {"inventory_no": "库存编号", "name": "名称", **{column: text for column, _, text in own},
                    "creator": "创建者", "create_time": "创建时间", "updater": "更新者", "update_time": "更新时间",
                    "deleted": "是否删除", "tenant_id": "租户编号"}
        return (f"CREATE SEQUENCE {name}_seq START 405; CREATE TABLE {name} ({', '.join(columns)}); "
                f"COMMENT ON TABLE {name} IS '字段名'; "
                + " ".join(f"COMMENT ON COLUMN {name}.{column} IS '{text}';" for column, text in comments.items()))
    return (f"CREATE TABLE {name} (inventory_no bigint NOT NULL AUTO_INCREMENT COMMENT '库存编号', "
            "name varchar(60) NOT NULL COMMENT '名称', "
            + "".join(f"{column} {kind} NULL COMMENT '{text}', " for column, kind, text in own)
            + "creator varchar(64) NULL DEFAULT '' COMMENT '创建者', "
            "create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间', "
            "updater varchar(64) NULL DEFAULT '' COMMENT '更新者', "
            "update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间', "
            "deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除', "
            "tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号', "
            "PRIMARY KEY (inventory_no)) AUTO_INCREMENT = 405 COMMENT = '字段名';")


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

    def generate_and_run(self, pk, date_condition=None):
        """date_condition 为 =、BETWEEN 或 LIKE 时把 birth_date 的查询条件改成它，只跑 TestGeneratedDateQuery。"""
        name = f"gen_inv_{pk}_{tag()}"
        run_sql(ddl(name, pk), rewrite=False)
        if date_condition == "LIKE" and not is_postgres():
            # 微秒值（PostgreSQL 的 timestamp 默认就是 6 位小数）
            run_sql(f"ALTER TABLE {name} MODIFY happen_time datetime(6) NULL COMMENT '发生时间';", rewrite=False)
        table_id = import_one(name)
        data = detail(table_id)
        self.assertEqual([column["columnName"] for column in data["columns"] if column["primaryKey"]], [pk])
        birth = next(c for c in data["columns"] if c["columnName"] == "birth_date")
        self.assertEqual(birth["javaType"], "LocalDate")
        # CodegenBuilder 按属性名后缀 Date 默认 BETWEEN、参与查询
        self.assertEqual((birth["listOperation"], birth["listOperationCondition"]), (True, "BETWEEN"))
        # 响应里加上 deleted（BaseDO 字段默认不在响应里），核对读出的逻辑删除值
        body = update_body(data)
        for column in body["columns"]:
            if column["columnName"] == "deleted":
                column["listOperationResult"] = True
            if column["columnName"] == "birth_date" and date_condition:
                column["listOperationCondition"] = date_condition
            if column["columnName"] == "happen_time" and date_condition in ("BETWEEN", "LIKE"):
                # DATETIME 列：BETWEEN 核对生成的 DateTimeRange 文案，LIKE 核对到微秒的文本匹配
                column["listOperation"] = True
                column["listOperationCondition"] = date_condition
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        if date_condition:
            saved = next(c for c in detail(table_id)["columns"] if c["columnName"] == "birth_date")
            self.assertEqual(saved["listOperationCondition"], date_condition)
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

        # pageReqVO.vm：BETWEEN 为 LocalDate[]，其它条件为 LocalDate；LIKE 的 Java 生成代码编译不过，Go 按文本绑定
        bind = {"=": 'b.LocalDate("birthDate")', "LIKE": 'b.String("birthDate")'}.get(date_condition,
                                                                                   'b.LocalDateRange("birthDate")')
        self.assertIn(f"req.BirthDate = {bind}", source["handler.go"])
        code = "".join(source.values())
        # DATE 列的 = 与 BETWEEN 按 yyyy-MM-dd 文本绑定（同 MyBatis LocalDateTypeHandler 的 setObject(LocalDate)，60afe45）
        if date_condition == "=":
            self.assertIn('db.EqIfPresent(q, "birth_date", db.LocalDateValue(req.BirthDate))', code)
        if date_condition == "BETWEEN":
            self.assertIn('db.BetweenLocalDateIfPresent(q, "birth_date", req.BirthDate[0], req.BirthDate[1])', code)
        if date_condition == "LIKE":
            # 日期列的 LIKE 对显式格式化的列文本匹配（b587b27 及之前 PostgreSQL 为 date ~~ unknown，f585f47 为 CAST 文本）
            self.assertIn('db.LikeDateIfPresent(q, "birth_date", req.BirthDate)', code)
            self.assertIn('db.LikeDateTimeIfPresent(q, "happen_time", req.HappenTime)', code)
        if date_condition == "BETWEEN":
            # 生成的 LocalDateTime[] 用 DateTimeRange（文案同生成的 VO），不用手写模块的 TimeRange
            self.assertIn('req.HappenTime = b.DateTimeRange("happenTime")', source["handler.go"])

        go_env = {key: value for key, value in os.environ.items() if key != "GOROOT"}
        go_env.update(GOTOOLCHAIN="local", GOFLAGS="-mod=readonly -buildvcs=false", CODEGEN_RUN_DB=database_url(),
                      CODEGEN_RUN_TOKEN=root_token(), CODEGEN_RUN_TENANT=str(root_admin()["tenant_id"]),
                      CODEGEN_DATE_CONDITION=date_condition or "",
                      PATH=os.path.dirname(go_binary()) + os.pathsep + os.environ.get("PATH", ""))
        pattern = ("^TestGeneratedDateQuery$" if date_condition
                   else "^TestGenerated(Runs|HTTP|ExplicitID|DeletedWithoutDefault)$")
        result = subprocess.run([go_binary(), "test", "-count=1", "-v", "-run", pattern,
                                 "./" + target.relative_to(GO_MODULE).as_posix()],
                                cwd=GO_MODULE, env=go_env, capture_output=True, text=True, timeout=600)
        output = (result.stdout + result.stderr).replace(env("E2E_DB_PASSWORD"), "***").replace(root_token(), "***")
        self.assertEqual(result.returncode, 0, output)
        if date_condition:
            self.assertIn("--- PASS: TestGeneratedDateQuery", output)
            for line in output.splitlines():
                if "EVIDENCE" in line:
                    print(f"[evidence] {pk} {line.strip()}", file=sys.stderr)
            # 五个时区各新增 4 行与跳变日 3 行，= 与 BETWEEN 另各有零年与公元 1 年 2 行（都已逻辑删除），另一个租户的
            # 5 行不动
            own = 5 * (7 + (2 if date_condition in ("=", "BETWEEN") else 0))
            rows = run_sql(f"SELECT {pk}, tenant_id, deleted + 0, birth_date FROM {name} ORDER BY {pk};")
            self.assertEqual(len(rows), own + 5, rows)
            self.assertEqual([row[1:3] for row in rows if row[1] == "999999"], [["999999", "0"]] * 5)
            self.assertEqual([row[2] for row in rows if row[1] != "999999"], ["1"] * own)
            print(f"[evidence] {pk} {date_condition} rows={rows}", file=sys.stderr)
            return
        self.assertIn("--- PASS: TestGeneratedHTTP", output)
        self.assertIn("--- PASS: TestGeneratedExplicitID", output)
        self.assertIn("--- PASS: TestGeneratedDeletedWithoutDefault", output)
        for line in output.splitlines():
            if "EVIDENCE" in line:
                print(f"[evidence] {pk} {line.strip()}", file=sys.stderr)
        rows = run_sql(f"SELECT {pk}, deleted + 0, updater FROM {name} ORDER BY {pk};")
        # Service 两个时区各 2 行，HTTP 五个时区各新增 10 行（400 与系统异常的请求都没有写入）、两个零点拨快与一个零点
        # 拨回的时区各另加 4 行，显式编号 2 行，都已逻辑删除
        total = 2 * 2 + 5 * 10 + 3 * 4 + 2
        self.assertEqual(len(rows), total, rows)
        self.assertEqual([row[1] for row in rows], ["1"] * total)
        self.assertEqual([row[2] for row in rows if int(row[0]) > 0][:4], ["1"] * 4)
        if is_postgres():
            self.assertEqual([row[0] for row in rows], [str(405 + i) for i in range(total)])
        else:
            self.assertEqual([row[0] for row in rows if row[0] in ("900001", "-900001")], ["-900001", "900001"])
        print(f"[evidence] {pk} rows={rows}", file=sys.stderr)

    def test_business_primary_key(self):
        self.generate_and_run("inventory_no")

    def test_id_primary_key(self):
        self.generate_and_run("id")

    def test_date_query_eq(self):
        self.generate_and_run("inventory_no", "=")
        self.generate_and_run("id", "=")

    def test_date_query_between(self):
        self.generate_and_run("inventory_no", "BETWEEN")
        self.generate_and_run("id", "BETWEEN")

    def test_date_query_like(self):
        self.generate_and_run("inventory_no", "LIKE")
        self.generate_and_run("id", "LIKE")

    def test_field_names(self):
        """管理端把属性名改成 $price、_1、x_1（Java 只要求非空，三者都是合法且不同的属性），连同普通的 id 列、page 与
        createdAt，下载 ZIP 编译后经 HTTP 新增、修改、详情与分页，直接 SQL 读回每一列。60afe45 复验：$price 生成
        X$price、下载为业务码 500；_1 与 x_1 都是 X_1、第二列被略过，新增成功而库里为 NULL、详情缺字段。"""
        name = f"gen_attr_{tag()}"
        run_sql(field_ddl(name), rewrite=False)
        table_id = import_one(name)
        body = update_body(detail(table_id))
        aliases = {"price": "$price", "u1": "_1", "x1": "x_1", "id": "id", "page": "page", "created_at": "createdAt"}
        for column in body["columns"]:
            if column["columnName"] in aliases:
                column.update(javaField=aliases[column["columnName"]], createOperation=True, updateOperation=True,
                              listOperationResult=True, listOperation=column["columnName"] in ("x1", "page"),
                              listOperationCondition="=")
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        stored = {c["columnName"]: c["javaField"] for c in detail(table_id)["columns"] if c["columnName"] in aliases}
        self.assertEqual(stored, aliases)
        status, _, data = request("GET", f"/admin-api/infra/codegen/download?tableId={table_id}",
                                  headers=bearer(root_token()), raw=True)
        self.assertTrue(data.startswith(b"PK"), (status, data[:300]))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            source = {Path(entry).name: archive.read(entry).decode("utf-8") for entry in archive.namelist()
                      if entry.endswith(".go")}
        self.assertEqual(sorted(source), ["errorcode.go", "handler.go", "model.go", "service.go"])
        model = " ".join(source["model.go"].split())
        handler = " ".join(source["handler.go"].split())
        for line in ['U0024price *string `gorm:"column:price"`', 'X_1 *string `gorm:"column:u1"`',
                     'X_1_2 *string `gorm:"column:x1"`', 'ID_2 *int64 `gorm:"column:id"`',
                     'Page_2 *int32 `gorm:"column:page"`',
                     'CreatedAt *time.Time `gorm:"column:created_at;autoCreateTime:false"`']:
            self.assertIn(line, model)
        for line in ['U0024price *string `json:"$price"`', 'X_1 *string `json:"_1"`', 'X_1_2 *string `json:"x_1"`',
                     'ID_2 *int64 `json:"id"`', 'Page_2 *int32 `json:"page"`', 'CreatedAt *time.Time `json:"createdAt"`']:
            self.assertIn(line, handler)
        print(f"[evidence] field-names model={[l.strip() for l in source['model.go'].splitlines() if 'gorm:' in l]}",
              file=sys.stderr)

        run_dir = RUN_ROOT / f"run-{tag()}"
        self.addCleanup(shutil.rmtree, run_dir, True)
        package = re.search(r"^package (\w+)", source["service.go"], re.M)[1]
        target = run_dir / package
        target.mkdir(parents=True)
        for file_name, code in source.items():
            (target / file_name).write_text(code, encoding="utf-8")
        (target / "generated_field_test.go").write_text(FIELD_PROOF.replace("PKG", package), encoding="utf-8")
        go_env = {key: value for key, value in os.environ.items() if key != "GOROOT"}
        go_env.update(GOTOOLCHAIN="local", GOFLAGS="-mod=readonly -buildvcs=false", CODEGEN_RUN_DB=database_url(),
                      CODEGEN_RUN_TOKEN=root_token(), CODEGEN_RUN_TENANT=str(root_admin()["tenant_id"]),
                      PATH=os.path.dirname(go_binary()) + os.pathsep + os.environ.get("PATH", ""))
        result = subprocess.run([go_binary(), "test", "-count=1", "-v", "-run", "^TestGeneratedFieldNames$",
                                 "./" + target.relative_to(GO_MODULE).as_posix()],
                                cwd=GO_MODULE, env=go_env, capture_output=True, text=True, timeout=600)
        output = (result.stdout + result.stderr).replace(env("E2E_DB_PASSWORD"), "***").replace(root_token(), "***")
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("--- PASS: TestGeneratedFieldNames", output)
        for line in output.splitlines():
            if "EVIDENCE" in line:
                print(f"[evidence] {line.strip()}", file=sys.stderr)
        row_id = re.search(r"^FIELD_ROW_ID=(\d+)$", output, re.M)[1]
        text = "CAST(created_at AS TEXT)" if is_postgres() else "CAST(created_at AS CHAR)"
        rows = run_sql(f"SELECT name, price, u1, x1, id, page, {text} FROM {name} WHERE inventory_no = {row_id};",
                       rewrite=False)
        print(f"[evidence] field-names row {row_id}={rows}", file=sys.stderr)
        self.assertEqual(rows, [["字段名-改", "p-2", "u-1", "x-2", "7002", "4", "2024-05-06 07:08:09"]])


if __name__ == "__main__":
    unittest.main()
