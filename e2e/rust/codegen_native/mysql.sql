-- 代码生成 Rust 原生后端验收的探测表（e2e/rust/codegen_native.sh，run.sh --init-sql-dir 在服务启动前执行）。
-- infra_demo_order：业务主键 order_no（不叫 id），带租户、逻辑删除与审计列，原生 DATE 列 ship_date，
--   tinyint、bit(1)、double、bigint 与关键字列名 type；
-- infra_demo_plain：主键 id，没有租户、审计与逻辑删除列（物理删除），非空 DATE 列 visit_date；
-- infra_demo_flag：布尔型逻辑删除列 deleted tinyint(1)（元数据为 BIT），生成配置里把 tenant_id、updater、
--   update_time 的 javaField 改名（codegen_native_generate.py），update_time 没有 ON UPDATE、由应用写；
--   物理列 updater、update_time 在 creator 之前（新增时两处共用 operator）；
-- infra_demo_alias：生成配置把 title、status、quantity、price、remark__text 的 javaField 改成 foo_bar、foo__bar、
--   fooBar2、ordinaryPrice、remarkText（前两个落到同一个 Rust 字段名与列枚举名），列名 remark__text 带连续下划线；
--   price 改成 _1、$price 时只核对预览输出 Java 后端。
CREATE TABLE infra_demo_order (
  order_no bigint NOT NULL AUTO_INCREMENT COMMENT '订单编号',
  title varchar(64) NOT NULL COMMENT '订单标题',
  status tinyint NOT NULL DEFAULT 0 COMMENT '订单状态',
  ship_date date NULL COMMENT '发货日期',
  paid bit(1) NULL COMMENT '是否付款',
  amount double NULL COMMENT '订单金额',
  buyer_id bigint NULL COMMENT '买家编号',
  type varchar(16) NULL COMMENT '订单类型',
  remark varchar(255) NULL COMMENT '备注',
  creator varchar(64) NULL DEFAULT '' COMMENT '创建者',
  create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updater varchar(64) NULL DEFAULT '' COMMENT '更新者',
  update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除',
  tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',
  PRIMARY KEY (order_no)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '演示订单表';

CREATE TABLE infra_demo_plain (
  id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
  name varchar(64) NULL COMMENT '名称',
  visit_date date NOT NULL COMMENT '到访日期',
  arrived_at datetime NULL COMMENT '到访时间',
  PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '演示到访表';

CREATE TABLE infra_demo_flag (
  id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
  name varchar(64) NOT NULL COMMENT '名称',
  updater varchar(64) NULL DEFAULT '' COMMENT '更新者',
  update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '更新时间',
  creator varchar(64) NULL DEFAULT '' COMMENT '创建者',
  create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  deleted tinyint(1) NOT NULL DEFAULT 0 COMMENT '是否删除',
  tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',
  PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '演示标记表';

CREATE TABLE infra_demo_alias (
  id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
  title varchar(64) NOT NULL COMMENT '标题',
  status int NOT NULL DEFAULT 0 COMMENT '状态',
  quantity int NULL COMMENT '数量',
  price int NULL COMMENT '价格',
  remark__text varchar(255) NULL COMMENT '备注',
  PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '演示别名表';

-- 在 System 接入实际字典导出的模块。
CREATE TABLE system_demo_state (
  id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
  status int NOT NULL COMMENT '状态',
  PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '演示状态表';
