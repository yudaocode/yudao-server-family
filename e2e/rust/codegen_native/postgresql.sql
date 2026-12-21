-- 代码生成 Rust 原生后端验收的探测表（e2e/rust/codegen_native.sh，run.sh --init-sql-dir 在服务启动前执行）。
-- 与 mysql.sql 同构，按根 PostgreSQL 脚本的写法：主键没有默认值，另建 <表名>_seq；int2、bool、float8。
CREATE TABLE infra_demo_order (
  order_no int8 NOT NULL,
  title varchar(64) NOT NULL,
  status int2 NOT NULL DEFAULT 0,
  ship_date date NULL,
  paid bool NULL,
  amount float8 NULL,
  buyer_id int8 NULL,
  type varchar(16) NULL,
  remark varchar(255) NULL,
  creator varchar(64) NULL DEFAULT '',
  create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updater varchar(64) NULL DEFAULT '',
  update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted int2 NOT NULL DEFAULT 0,
  tenant_id int8 NOT NULL DEFAULT 0,
  PRIMARY KEY (order_no)
);
COMMENT ON COLUMN infra_demo_order.order_no IS '订单编号';
COMMENT ON COLUMN infra_demo_order.title IS '订单标题';
COMMENT ON COLUMN infra_demo_order.status IS '订单状态';
COMMENT ON COLUMN infra_demo_order.ship_date IS '发货日期';
COMMENT ON COLUMN infra_demo_order.paid IS '是否付款';
COMMENT ON COLUMN infra_demo_order.amount IS '订单金额';
COMMENT ON COLUMN infra_demo_order.buyer_id IS '买家编号';
COMMENT ON COLUMN infra_demo_order.type IS '订单类型';
COMMENT ON COLUMN infra_demo_order.remark IS '备注';
COMMENT ON COLUMN infra_demo_order.creator IS '创建者';
COMMENT ON COLUMN infra_demo_order.create_time IS '创建时间';
COMMENT ON COLUMN infra_demo_order.updater IS '更新者';
COMMENT ON COLUMN infra_demo_order.update_time IS '更新时间';
COMMENT ON COLUMN infra_demo_order.deleted IS '是否删除';
COMMENT ON COLUMN infra_demo_order.tenant_id IS '租户编号';
COMMENT ON TABLE infra_demo_order IS '演示订单表';
CREATE SEQUENCE infra_demo_order_seq START 1;

CREATE TABLE infra_demo_plain (
  id int8 NOT NULL,
  name varchar(64) NULL,
  visit_date date NOT NULL,
  arrived_at timestamp NULL,
  PRIMARY KEY (id)
);
COMMENT ON COLUMN infra_demo_plain.id IS '编号';
COMMENT ON COLUMN infra_demo_plain.name IS '名称';
COMMENT ON COLUMN infra_demo_plain.visit_date IS '到访日期';
COMMENT ON COLUMN infra_demo_plain.arrived_at IS '到访时间';
COMMENT ON TABLE infra_demo_plain IS '演示到访表';
CREATE SEQUENCE infra_demo_plain_seq START 1;

-- 布尔型逻辑删除列 deleted boolean（元数据为 BIT），tenant_id、updater、update_time 的 javaField 在生成配置里改名，
-- 物理列 updater、update_time 在 creator 之前
CREATE TABLE infra_demo_flag (
  id int8 NOT NULL,
  name varchar(64) NOT NULL,
  updater varchar(64) NULL DEFAULT '',
  update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  creator varchar(64) NULL DEFAULT '',
  create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted bool NOT NULL DEFAULT false,
  tenant_id int8 NOT NULL DEFAULT 0,
  PRIMARY KEY (id)
);
COMMENT ON COLUMN infra_demo_flag.id IS '编号';
COMMENT ON COLUMN infra_demo_flag.name IS '名称';
COMMENT ON COLUMN infra_demo_flag.creator IS '创建者';
COMMENT ON COLUMN infra_demo_flag.create_time IS '创建时间';
COMMENT ON COLUMN infra_demo_flag.updater IS '更新者';
COMMENT ON COLUMN infra_demo_flag.update_time IS '更新时间';
COMMENT ON COLUMN infra_demo_flag.deleted IS '是否删除';
COMMENT ON COLUMN infra_demo_flag.tenant_id IS '租户编号';
COMMENT ON TABLE infra_demo_flag IS '演示标记表';
CREATE SEQUENCE infra_demo_flag_seq START 1;

-- 生成配置改名后撞名的字段（见 mysql.sql 文件头），列名 remark__text 带连续下划线
CREATE TABLE infra_demo_alias (
  id int8 NOT NULL,
  title varchar(64) NOT NULL,
  status int4 NOT NULL DEFAULT 0,
  quantity int4 NULL,
  price int4 NULL,
  remark__text varchar(255) NULL,
  PRIMARY KEY (id)
);
COMMENT ON COLUMN infra_demo_alias.id IS '编号';
COMMENT ON COLUMN infra_demo_alias.title IS '标题';
COMMENT ON COLUMN infra_demo_alias.status IS '状态';
COMMENT ON COLUMN infra_demo_alias.quantity IS '数量';
COMMENT ON COLUMN infra_demo_alias.price IS '价格';
COMMENT ON COLUMN infra_demo_alias.remark__text IS '备注';
COMMENT ON TABLE infra_demo_alias IS '演示别名表';
CREATE SEQUENCE infra_demo_alias_seq START 1;

-- 只在 PostgreSQL：自定义枚举与 timestamptz 在导入的元数据里归为 VARCHAR、TIMESTAMP，Rust 生成按实际类型确认后
-- 输出 Java 后端（第一段只核对预览，不接入）
CREATE TYPE infra_demo_mood AS ENUM ('happy', 'sad');
CREATE TABLE infra_demo_typed (
  id int8 NOT NULL,
  mood infra_demo_mood NULL,
  happened_at timestamptz NULL,
  PRIMARY KEY (id)
);
COMMENT ON COLUMN infra_demo_typed.id IS '编号';
COMMENT ON COLUMN infra_demo_typed.mood IS '心情';
COMMENT ON COLUMN infra_demo_typed.happened_at IS '发生时间';
COMMENT ON TABLE infra_demo_typed IS '演示类型表';
CREATE SEQUENCE infra_demo_typed_seq START 1;

-- 在 System 接入实际字典导出的模块。
CREATE TABLE system_demo_state (
  id int8 NOT NULL,
  status int4 NOT NULL,
  PRIMARY KEY (id)
);
COMMENT ON TABLE system_demo_state IS '演示状态表';
COMMENT ON COLUMN system_demo_state.id IS '编号';
COMMENT ON COLUMN system_demo_state.status IS '状态';
CREATE SEQUENCE system_demo_state_seq START 1;
