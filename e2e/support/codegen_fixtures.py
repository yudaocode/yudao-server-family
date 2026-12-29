"""代码生成表结构探针和 Java 元数据。"""

from functools import lru_cache
import json
import os

from e2e_support import is_postgres, is_sqlserver, run_sql

PROBE_DDL = [
    """CREATE TABLE probe_types (
      id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
      c_int int NOT NULL COMMENT '整数',
      c_int_unsigned int unsigned NULL COMMENT '无符号整数',
      c_mediumint mediumint NULL COMMENT '中整数',
      c_smallint smallint NULL COMMENT '小整数',
      c_tinyint tinyint NOT NULL DEFAULT 0 COMMENT '状态',
      c_tinyint1 tinyint(1) NULL COMMENT '布尔小整数',
      c_bool bool NULL COMMENT '布尔',
      c_bit1 bit(1) NOT NULL DEFAULT b'0' COMMENT '是否',
      c_bit8 bit(8) NULL COMMENT '位串',
      c_dec102 decimal(10,2) NULL COMMENT '金额 price',
      c_dec100 decimal(10,0) NULL COMMENT '十位',
      c_dec50 decimal(5,0) NULL COMMENT '五位',
      c_dec40 decimal(4,0) NULL COMMENT '四位',
      c_dec190 decimal(19,0) NULL COMMENT '十九位',
      c_num123 numeric(12,3) NULL COMMENT '数值',
      c_float float NULL COMMENT '单精度',
      c_double double NULL COMMENT '双精度',
      c_char char(10) NULL COMMENT '定长',
      c_varchar varchar(255) NOT NULL DEFAULT '' COMMENT '名字 \\"双引号\\" ''单引号''',
      c_tinytext tinytext NULL COMMENT '短文本',
      c_text text NULL COMMENT '内容 content',
      c_mediumtext mediumtext NULL COMMENT '中文本',
      c_longtext longtext NULL COMMENT '长文本',
      c_json json NULL COMMENT 'JSON',
      c_enum enum('a','b') NULL COMMENT '枚举 type',
      c_set set('x','y') NULL COMMENT '集合',
      c_date date NULL COMMENT '日期',
      c_datetime datetime NOT NULL COMMENT '创建时间',
      c_datetime3 datetime(3) NULL COMMENT '毫秒时间',
      c_timestamp timestamp NULL COMMENT '时间戳',
      c_time time NULL COMMENT '时刻',
      c_year year NULL COMMENT '年份',
      c_binary binary(16) NULL COMMENT '二进制',
      c_varbinary varbinary(32) NULL COMMENT '变长二进制',
      c_tinyblob tinyblob NULL COMMENT '小块',
      c_blob blob NULL COMMENT '块',
      c_mediumblob mediumblob NULL COMMENT '中块',
      c_longblob longblob NULL COMMENT '长块',
      USER_ID bigint NULL COMMENT '用户编号',
      userName varchar(30) NULL COMMENT '用户名',
      avatar_url varchar(255) NULL COMMENT '头像地址',
      cancel_reason varchar(255) NULL COMMENT '原因',
      memo varchar(255) NULL COMMENT '备注 memo',
      creator varchar(64) NULL DEFAULT '' COMMENT '创建者',
      create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
      updater varchar(64) NULL DEFAULT '' COMMENT '更新者',
      update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
      deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除',
      tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',
      PRIMARY KEY (id)
    ) COMMENT = '类型探测表'""",
    "CREATE TABLE probe_nopk (name varchar(20) NOT NULL COMMENT '名称', sort int NULL COMMENT '排序') "
    "COMMENT = '无主键\\r\\n两行'",
    "CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY COMMENT '编号')",
    "CREATE TABLE probe_blank (id bigint NOT NULL PRIMARY KEY COMMENT '  ') COMMENT = '  '",
    "CREATE TABLE probe_colnull (id bigint NOT NULL PRIMARY KEY COMMENT '编号', x int NULL) COMMENT = '字段缺注释'",
    "CREATE TABLE probe_multipk (a int NOT NULL COMMENT 'A', b int NOT NULL COMMENT 'B', PRIMARY KEY (a, b)) "
    "COMMENT = '联合主键'",
    "CREATE TABLE Probe_Upper (Id bigint NOT NULL PRIMARY KEY COMMENT '编号') COMMENT = '大写表名'",
    # 列表时按名排除的表
    "CREATE TABLE act_e2e_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = '工作流'",
    "CREATE TABLE QRTZ_E2E_CG (id int PRIMARY KEY COMMENT 'x') COMMENT = '定时'",
    "CREATE TABLE hs_e2e_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = 'hs'",
    "CREATE TABLE `e2e_cg$x` (id int PRIMARY KEY COMMENT 'x') COMMENT = 'dollar'",
    "CREATE VIEW probe_view AS SELECT id FROM probe_types",
]


def sqlserver_description(table, comment, column=None):
    """SQL Server 用 extended property 保存 Java DatabaseMetaData 读取的表/字段注释。"""
    value = comment.replace("'", "''")
    statement = ("EXEC sys.sp_addextendedproperty @name=N'MS_Description', "
                 f"@value=N'{value}', @level0type=N'SCHEMA', @level0name=N'dbo', "
                 f"@level1type=N'TABLE', @level1name=N'{table}'")
    if column is not None:
        statement += f", @level2type=N'COLUMN', @level2name=N'{column}'"
    return statement


# SQL Server 没有 MySQL 的 COMMENT、ENUM、SET、AUTO_INCREMENT 和独立批次外的 CREATE VIEW。
# 探针仍然保持同一组表名、字段名和中文注释，注释改用 SQL Server 原生 extended property。
PROBE_DDL_SQLSERVER = [
    """CREATE TABLE probe_types (
      id BIGINT IDENTITY(1,1) NOT NULL,
      c_int INT NOT NULL,
      c_int_unsigned INT NULL,
      c_mediumint INT NULL,
      c_smallint SMALLINT NULL,
      c_tinyint TINYINT NOT NULL DEFAULT 0,
      c_tinyint1 BIT NULL,
      c_bool BIT NULL,
      c_bit1 BIT NOT NULL DEFAULT 0,
      c_bit8 BINARY(8) NULL,
      c_dec102 DECIMAL(10,2) NULL,
      c_dec100 DECIMAL(10,0) NULL,
      c_dec50 DECIMAL(5,0) NULL,
      c_dec40 DECIMAL(4,0) NULL,
      c_dec190 DECIMAL(19,0) NULL,
      c_num123 NUMERIC(12,3) NULL,
      c_float REAL NULL,
      c_double FLOAT NULL,
      c_char CHAR(10) NULL,
      c_varchar NVARCHAR(255) NOT NULL DEFAULT N'',
      c_tinytext NVARCHAR(255) NULL,
      c_text NVARCHAR(MAX) NULL,
      c_mediumtext NVARCHAR(MAX) NULL,
      c_longtext NVARCHAR(MAX) NULL,
      c_json NVARCHAR(MAX) NULL,
      c_enum NVARCHAR(1) NULL,
      c_set NVARCHAR(3) NULL,
      c_date DATE NULL,
      c_datetime DATETIME2 NOT NULL,
      c_datetime3 DATETIME2(3) NULL,
      c_timestamp DATETIME2 NULL,
      c_time TIME NULL,
      c_year SMALLINT NULL,
      c_binary BINARY(16) NULL,
      c_varbinary VARBINARY(32) NULL,
      c_tinyblob VARBINARY(255) NULL,
      c_blob VARBINARY(MAX) NULL,
      c_mediumblob VARBINARY(MAX) NULL,
      c_longblob VARBINARY(MAX) NULL,
      USER_ID BIGINT NULL,
      userName NVARCHAR(30) NULL,
      avatar_url NVARCHAR(255) NULL,
      cancel_reason NVARCHAR(255) NULL,
      memo NVARCHAR(255) NULL,
      creator NVARCHAR(64) NULL DEFAULT N'',
      create_time DATETIME2 NOT NULL DEFAULT SYSDATETIME(),
      updater NVARCHAR(64) NULL DEFAULT N'',
      update_time DATETIME2 NOT NULL DEFAULT SYSDATETIME(),
      deleted BIT NOT NULL DEFAULT 0,
      tenant_id BIGINT NOT NULL DEFAULT 0,
      CONSTRAINT PK_probe_types PRIMARY KEY (id)
    )""",
    sqlserver_description("probe_types", "类型探测表"),
    *(sqlserver_description("probe_types", comment, column) for column, comment in (
        ("id", "编号"), ("c_int", "整数"), ("c_int_unsigned", "无符号整数"), ("c_mediumint", "中整数"),
        ("c_smallint", "小整数"), ("c_tinyint", "状态"), ("c_tinyint1", "布尔小整数"), ("c_bool", "布尔"),
        ("c_bit1", "是否"), ("c_bit8", "位串"), ("c_dec102", "金额 price"), ("c_dec100", "十位"),
        ("c_dec50", "五位"), ("c_dec40", "四位"), ("c_dec190", "十九位"), ("c_num123", "数值"),
        ("c_float", "单精度"), ("c_double", "双精度"), ("c_char", "定长"),
        ("c_varchar", "名字 \"双引号\" '单引号'"), ("c_tinytext", "短文本"), ("c_text", "内容 content"),
        ("c_mediumtext", "中文本"), ("c_longtext", "长文本"), ("c_json", "JSON"), ("c_enum", "枚举 type"),
        ("c_set", "集合"), ("c_date", "日期"), ("c_datetime", "创建时间"), ("c_datetime3", "毫秒时间"),
        ("c_timestamp", "时间戳"), ("c_time", "时刻"), ("c_year", "年份"), ("c_binary", "二进制"),
        ("c_varbinary", "变长二进制"), ("c_tinyblob", "小块"), ("c_blob", "块"), ("c_mediumblob", "中块"),
        ("c_longblob", "长块"), ("USER_ID", "用户编号"), ("userName", "用户名"), ("avatar_url", "头像地址"),
        ("cancel_reason", "原因"), ("memo", "备注 memo"), ("creator", "创建者"), ("create_time", "创建时间"),
        ("updater", "更新者"), ("update_time", "更新时间"), ("deleted", "是否删除"), ("tenant_id", "租户编号"))),
    "CREATE TABLE probe_nopk (name NVARCHAR(20) NOT NULL, sort INT NULL)",
    sqlserver_description("probe_nopk", "无主键\r\n两行"),
    sqlserver_description("probe_nopk", "名称", "name"), sqlserver_description("probe_nopk", "排序", "sort"),
    "CREATE TABLE probe_nocomment (id BIGINT NOT NULL CONSTRAINT PK_probe_nocomment PRIMARY KEY)",
    sqlserver_description("probe_nocomment", "编号", "id"),
    "CREATE TABLE probe_blank (id BIGINT NOT NULL CONSTRAINT PK_probe_blank PRIMARY KEY)",
    sqlserver_description("probe_blank", "  "), sqlserver_description("probe_blank", "  ", "id"),
    "CREATE TABLE probe_colnull (id BIGINT NOT NULL CONSTRAINT PK_probe_colnull PRIMARY KEY, x INT NULL)",
    sqlserver_description("probe_colnull", "字段缺注释"), sqlserver_description("probe_colnull", "编号", "id"),
    "CREATE TABLE probe_multipk (a INT NOT NULL, b INT NOT NULL, CONSTRAINT PK_probe_multipk PRIMARY KEY (a, b))",
    sqlserver_description("probe_multipk", "联合主键"), sqlserver_description("probe_multipk", "A", "a"),
    sqlserver_description("probe_multipk", "B", "b"),
    "CREATE TABLE Probe_Upper (Id BIGINT NOT NULL CONSTRAINT PK_Probe_Upper PRIMARY KEY)",
    sqlserver_description("Probe_Upper", "大写表名"), sqlserver_description("Probe_Upper", "编号", "Id"),
    "CREATE TABLE act_e2e_cg (id INT PRIMARY KEY)", sqlserver_description("act_e2e_cg", "工作流"),
    "CREATE TABLE QRTZ_E2E_CG (id INT PRIMARY KEY)", sqlserver_description("QRTZ_E2E_CG", "定时"),
    "CREATE TABLE hs_e2e_cg (id INT PRIMARY KEY)", sqlserver_description("hs_e2e_cg", "hs"),
    "CREATE TABLE [e2e_cg$x] (id INT PRIMARY KEY)", sqlserver_description("e2e_cg$x", "dollar"),
    "EXEC(N'CREATE VIEW dbo.probe_view AS SELECT id FROM dbo.probe_types')",
    sqlserver_description("probe_view", "VIEW").replace("@level1type=N'TABLE'", "@level1type=N'VIEW'"),
]

# openGauss 在父表 DDL 内声明分区，子分区存入 pg_partition，不能单独 CREATE TABLE ... PARTITION OF。
_PARTITION_TABLE = "CREATE TABLE probe_part (id bigint NOT NULL, d date NOT NULL) PARTITION BY RANGE (d)"
_PARTITION_DDL = [
    _PARTITION_TABLE + " (PARTITION probe_part_before VALUES LESS THAN ('2026-01-01'), "
                       "PARTITION probe_part_2026 VALUES LESS THAN ('2027-01-01'))",
] if os.environ.get("E2E_DB_KIND") == "opengauss" else [
    _PARTITION_TABLE,
    "CREATE TABLE probe_part_2026 PARTITION OF probe_part FOR VALUES FROM ('2026-01-01') TO ('2027-01-01')",
]

# 表、字段与 Rust 侧 PROBE_DDL_POSTGRES 一致（字段推导对照同一份 Java 结果）
PROBE_DDL_POSTGRES = [
    "CREATE TYPE e2e_cg_mood AS ENUM ('a', 'b')",
    "CREATE DOMAIN e2e_cg_domain AS varchar(16) NOT NULL",
    """CREATE TABLE probe_types (
      id bigint NOT NULL,
      c_int int NOT NULL,
      c_smallint smallint NULL,
      c_dropped int NULL,
      c_bool bool NULL,
      c_bit1 bit(1) NOT NULL DEFAULT B'0',
      c_bit8 bit(8) NULL,
      c_varbit varbit(8) NULL,
      c_dec102 numeric(10,2) NULL,
      c_dec100 numeric(10,0) NULL,
      c_dec50 numeric(5,0) NULL,
      c_dec40 numeric(4,0) NULL,
      c_dec190 numeric(19,0) NULL,
      c_numeric numeric NULL,
      c_real real NULL,
      c_double double precision NULL,
      c_money money NULL,
      c_char char(10) NULL,
      c_varchar varchar(255) NOT NULL DEFAULT '',
      c_text text NULL,
      c_json json NULL,
      c_jsonb jsonb NULL,
      c_uuid uuid NULL,
      c_xml xml NULL,
      c_inet inet NULL,
      c_date date NULL,
      c_timestamp timestamp NOT NULL,
      c_timestamp3 timestamp(3) NULL,
      c_timestamptz timestamptz NULL,
      c_time time NULL,
      c_timetz timetz NULL,
      c_bytea bytea NULL,
      c_int_array int[] NULL,
      c_enum e2e_cg_mood NULL,
      c_domain e2e_cg_domain,
      c_oid oid NULL,
      c_name name NULL,
      "USER_ID" bigint NULL,
      "userName" varchar(30) NULL,
      avatar_url varchar(255) NULL,
      cancel_reason varchar(255) NULL,
      memo varchar(255) NULL,
      creator varchar(64) NULL DEFAULT '',
      create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updater varchar(64) NULL DEFAULT '',
      update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      deleted int2 NOT NULL DEFAULT 0,
      tenant_id int8 NOT NULL DEFAULT 0,
      PRIMARY KEY (id)
    )""",
    "ALTER TABLE probe_types DROP COLUMN c_dropped",
    "COMMENT ON TABLE probe_types IS '类型探测表'",
    *(f"COMMENT ON COLUMN probe_types.{column} IS '{comment}'" for column, comment in (
        ("id", "编号"), ("c_int", "整数"), ("c_smallint", "小整数"), ("c_bool", "布尔"), ("c_bit1", "是否"),
        ("c_bit8", "位串"), ("c_varbit", "变长位串"), ("c_dec102", "金额 price"), ("c_dec100", "十位"),
        ("c_dec50", "五位"), ("c_dec40", "四位"), ("c_dec190", "十九位"), ("c_numeric", "数值"), ("c_real", "单精度"),
        ("c_double", "双精度"), ("c_money", "货币"), ("c_char", "定长"), ("c_varchar", "名字 \"双引号\" ''单引号''"),
        ("c_text", "内容 content"), ("c_json", "JSON"), ("c_jsonb", "JSONB"), ("c_uuid", "UUID"), ("c_xml", "XML"),
        ("c_inet", "地址"), ("c_date", "日期"), ("c_timestamp", "创建时间"), ("c_timestamp3", "毫秒时间"),
        ("c_timestamptz", "时区时间"), ("c_time", "时刻"), ("c_timetz", "时区时刻"), ("c_bytea", "二进制"),
        ("c_int_array", "数组"), ("c_enum", "枚举 type"), ("c_domain", "域"), ("c_oid", "对象编号"), ("c_name", "名称"),
        ('"USER_ID"', "用户编号"), ('"userName"', "用户名"), ("avatar_url", "头像地址"), ("cancel_reason", "原因"),
        ("memo", "备注 memo"), ("creator", "创建者"), ("create_time", "创建时间"), ("updater", "更新者"),
        ("update_time", "更新时间"), ("deleted", "是否删除"), ("tenant_id", "租户编号"))),
    "CREATE TABLE probe_nopk (name varchar(20) NOT NULL, sort int NULL)",
    "COMMENT ON TABLE probe_nopk IS E'无主键\\r\\n两行'",
    "COMMENT ON COLUMN probe_nopk.name IS '名称'",
    "COMMENT ON COLUMN probe_nopk.sort IS '排序'",
    "CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY)",
    "COMMENT ON COLUMN probe_nocomment.id IS '编号'",
    "CREATE TABLE probe_blank (id bigint NOT NULL PRIMARY KEY)",
    "COMMENT ON TABLE probe_blank IS '  '",
    "COMMENT ON COLUMN probe_blank.id IS '  '",
    "CREATE TABLE probe_colnull (id bigint NOT NULL PRIMARY KEY, x int NULL)",
    "COMMENT ON TABLE probe_colnull IS '字段缺注释'",
    "COMMENT ON COLUMN probe_colnull.id IS '编号'",
    "CREATE TABLE probe_multipk (a int NOT NULL, b int NOT NULL, PRIMARY KEY (b, a))",
    "COMMENT ON TABLE probe_multipk IS '联合主键'",
    "COMMENT ON COLUMN probe_multipk.a IS 'A'",
    "COMMENT ON COLUMN probe_multipk.b IS 'B'",
    'CREATE TABLE "Probe_Upper" ("Id" bigint NOT NULL PRIMARY KEY)',
    """COMMENT ON TABLE "Probe_Upper" IS '大写表名'""",
    """COMMENT ON COLUMN "Probe_Upper"."Id" IS '编号'""",
    *_PARTITION_DDL,
    "COMMENT ON TABLE probe_part IS '分区表'",
    # 列表时按名排除的表；视图、物化视图不列出
    "CREATE TABLE act_e2e_cg (id int PRIMARY KEY)",
    'CREATE TABLE "QRTZ_E2E_CG" (id int PRIMARY KEY)',
    "CREATE TABLE hs_e2e_cg (id int PRIMARY KEY)",
    'CREATE TABLE "e2e_cg$x" (id int PRIMARY KEY)',
    "CREATE VIEW probe_view AS SELECT id FROM probe_types",
    "CREATE MATERIALIZED VIEW probe_mview AS SELECT id FROM probe_types",
]

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                       "codegen_postgres_meta.json" if is_postgres() else "codegen_mysql_meta.json")
_PROBES = False


@lru_cache(maxsize=1)
def _is_gaussdb():
    # MogDB 和 openGauss 也使用 opengauss 方言，只有 GaussDB 不支持 DOMAIN。
    return os.environ.get("E2E_DB_KIND") == "opengauss" and "GaussDB Kernel" in run_sql("SELECT version()")[0][0]



def setup_probes():
    """本轮库建一次探测表（各用例共用，导入后的修改都在本轮新建的表上做）。"""
    global _PROBES
    if not _PROBES:
        if is_sqlserver():
            run_sql(";\n".join(PROBE_DDL_SQLSERVER) + ";", rewrite=False)
        elif is_postgres():
            if _is_gaussdb():
                PROBE_DDL_POSTGRES[:] = [stmt.replace("      c_domain e2e_cg_domain,\n", "")
                                         for stmt in PROBE_DDL_POSTGRES if "CREATE DOMAIN" not in stmt
                                         and "probe_types.c_domain" not in stmt
                                         and "CREATE MATERIALIZED VIEW" not in stmt]
            run_sql(";\n".join(PROBE_DDL_POSTGRES) + ";", rewrite=False)
        else:
            run_sql(";\n".join(PROBE_DDL) + ";")
        _PROBES = True


def fixture():
    with open(FIXTURE, encoding="utf-8") as handle:
        tables = {item["name"]: item for item in json.load(handle)}
    if is_sqlserver():
        # Java 9be291b8 的 DatabaseTableServiceImpl 对 SQL Server 走 SQLQuery。
        # 数据类型来自 mssql-jdbc，Java 类型按 Generator 3.5.18.1 SqlServerTypeConvert。
        # 同名字段保留原样本的注释、必填、操作和展示断言，仅覆盖本库 DDL 对应的类型。
        types = {
            "c_smallint": ("SMALLINT", "Integer"), "c_bit8": ("BINARY", "byte[]"),
            "c_num123": ("NUMERIC", "Double"), "c_float": ("REAL", "Float"),
            "c_double": ("DOUBLE", "Float"), "c_year": ("SMALLINT", "Integer"),
        }
        for column in tables["probe_types"]["columns"]:
            name = column["columnName"]
            if name.startswith("c_dec"):
                column["javaType"] = "Double"
            elif name in types:
                column["dataType"], column["javaType"] = types[name]
            elif column["dataType"] in ("VARCHAR", "LONGVARCHAR") or name in ("c_enum", "c_set"):
                column["dataType"] = "NVARCHAR"
            elif column["dataType"] == "LONGVARBINARY":
                column["dataType"] = "VARBINARY"
        tables["probe_nopk"]["columns"][0]["dataType"] = "NVARCHAR"
    if _is_gaussdb():
        columns = tables["probe_types"]["columns"]
        columns.remove(next(c for c in columns if c["columnName"] == "c_domain"))
        for i, column in enumerate(columns, 1):
            column["ordinalPosition"] = i
    return tables


class PreviewAssertions:
    def assert_preview_files(self, files, name, module, business, simple):
        """所有预览都包含同一份菜单 SQL 与 Vue3 文件，后端产物按文件格式校验。"""
        paths = [item["filePath"] for item in files]
        self.assertEqual(paths[-3:], [
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue",
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/{simple}Form.vue",
            f"yudao-ui-admin-vue3/src/api/{module}/{business}/index.ts"])
        self.assertEqual(len(paths), len(set(paths)))
        codes = {item["filePath"]: item["code"] for item in files}
        sql_index = paths.index("sql/sql.sql")
        backend = paths[:sql_index]
        self.assertTrue(backend)
        for path in backend:
            self.assertTrue(codes[path].strip(), path)
        suffix = backend[0].rsplit(".", 1)[-1]
        if suffix == "java":
            # Java 的生成配置可以一起输出 H2 测试脚本。
            self.assertIn(paths[sql_index:-3], (["sql/sql.sql"], ["sql/sql.sql", "sql/h2.sql"]))
            self.assertTrue(all(path.startswith(f"yudao-module-{module}/") for path in backend))
            for ending in ("PageReqVO.java", "RespVO.java", "SaveReqVO.java", "Controller.java", "DO.java",
                           "Mapper.java", "Mapper.xml", "ServiceImpl.java", "Service.java"):
                self.assertTrue(any(path.endswith(ending) for path in backend), ending)
            model = next(codes[path] for path in backend if path.endswith("DO.java"))
            self.assertIn(name, model)
            return codes
        self.assertEqual(paths[sql_index:-3], ["sql/sql.sql"])
        if suffix == "go":
            prefix = f"go/internal/{module}/{business}/"
            self.assertEqual(backend, [prefix + file for file in ("model.go", "service.go", "handler.go", "errorcode.go")])
            self.assertIn(f"package {business}\n", codes[backend[0]])
            self.assertIn(f'const Table = "{name}"', codes[backend[0]])
        elif suffix == "ts":
            prefix = f"nodejs/src/{module}/{business}/{business}."
            self.assertEqual(backend, [prefix + part + ".ts" for part in
                                       ("repository", "service", "dto", "controller", "module", "error-code")])
            self.assertIn(f"_TABLE = '{name}';", codes[backend[0]])
            self.assertIn(f"export class {simple}Controller", codes[backend[3]])
            self.assertIn("@Module({", codes[backend[4]])
        elif suffix == "py":
            prefix = f"python/app/{module}/{business}/"
            self.assertEqual(backend, [prefix + part + ".py" for part in
                                       ("__init__", "models", "error_code", "schemas", "repository", "service", "router")])
            for path in backend:
                compile(codes[path], path, "exec", dont_inherit=True)
            self.assertIn(f'table = Table(\n    "{name}",\n', codes[backend[1]])
            self.assertIn(f'"{module}:', codes[backend[-1]])
        elif suffix == "cs":
            upper_module = module[:1].upper() + module[1:]
            upper_business = business[:1].upper() + business[1:]
            prefix = f"dotnet/src/{upper_module}/{upper_business}/{simple}"
            self.assertEqual(backend, [prefix + part + ".cs" for part in
                                       ("DO", "Dtos", "Service", "Controller", "ErrorCodes")])
            self.assertIn(f"namespace Yudao.Module.{upper_module}.{upper_business};\n", codes[backend[0]])
            self.assertIn(f'[SugarTable("{name}")]', codes[backend[0]])
            self.assertIn(f'[Route("admin-api/{module}/', codes[backend[3]])
        elif suffix == "php":
            php_name = "X" + simple if simple[:1].isdigit() else simple
            prefix = f"php/app/{module}/{business}/{php_name}"
            self.assertEqual(backend, [prefix + part + ".php" for part in
                                       ("DO", "SaveReqVO", "PageReqVO", "Repository", "Service", "Controller",
                                        "Routes", "ErrorCode")])
            model = codes[backend[0]]
            self.assertTrue(model.startswith(f"<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\{module}\\{business};\n"),
                            model)
            self.assertIn(f"public const string TABLE = '{name}';", model)
            self.assertIn(f"'/{module}/", codes[backend[6]])
        elif suffix == "rs":
            prefix = f"rust/{module}/src/"
            self.assertEqual(backend, [prefix + business + "/" + part + ".rs" for part in
                                       ("mod", "handler", "dto", "service", "repo")] +
                             [prefix + f"entity/{business}.rs", prefix + "error_code_手动操作.rs"])
            self.assertIn(f'#[sea_orm(table_name = "{name}")]', codes[backend[5]])
        else:
            self.fail(f"未知生成物：{backend}")
        return codes
