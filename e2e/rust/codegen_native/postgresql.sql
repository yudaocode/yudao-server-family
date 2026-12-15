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
  PRIMARY KEY (id)
);
COMMENT ON COLUMN infra_demo_plain.id IS '编号';
COMMENT ON COLUMN infra_demo_plain.name IS '名称';
COMMENT ON COLUMN infra_demo_plain.visit_date IS '到访日期';
COMMENT ON TABLE infra_demo_plain IS '演示到访表';
CREATE SEQUENCE infra_demo_plain_seq START 1;
