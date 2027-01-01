-- Python 服务部署到 PostgreSQL 时由部署方执行的序列初始化（python/AGENTS.md 第 13 节「PostgreSQL 主库的部署步骤」）。
-- 根 SQL 保持 Java 原样，服务启动不读写序列、不执行本脚本。只前移序列、不改数据，可重复执行：序列的下一个值已大于
-- 各表已用的编号时什么都不改，已超前的序列不回退。取号规则同已验证的 rust/deploy、go/deploy 的同名脚本；另按 5cf1aca
-- 的 Rust、.NET 离线实跑补了两处：受行级安全限制时报错（原脚本只读到策略允许的行，最大编号偏小却成功），两条序列在
-- 同一段里先查完再改（原脚本第一段先推进租户序列，第二段没有权限时退出，租户序列已改）。
--
-- 何时执行：
--   1. 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167 开始
--      （last_value 167、is_called f），而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant
--      只到 166）；首次创建租户取到 167，在新租户下查重角色报 1_002_002_001「已经存在名为【租户管理员】的角色」（同 Java），
--      整笔回滚、序列照样前移（03ec584 独立验收原样导入实测首次创建 167 失败，执行同样的推进后创建 173 成功）。
--   2. 修订前按表名取 system_oauth2_refresh_token_seq 的 Python（或其它实现的旧版本）写过刷新令牌的库：Java 9be291b 的
--      刷新令牌与访问令牌都取 system_oauth2_access_token_seq（第 13 节「System OAuth2 管理的差异」），刷新令牌编号可能
--      越过访问令牌序列。原样导入或只由 Java 写过的库不变。
--
-- 执行前提（不满足时「只前移」不成立）：导入或升级已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务新旧版本的全部实例、Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号与写入。
-- 脚本先读各表的最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚。根 SQL 的序列
-- 是默认的 CACHE 1，若改大了，旧会话预取的编号在 setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：新开 psql -X 会话，search_path 的第一个可用 schema 是导入的业务 schema（脚本扫描 current_schema()
-- 里的表，所有表与序列均限定在该 schema，缺失时直接报错，不沿搜索路径访问其它 schema 的同名对象）。执行账号是部署（运维）角色，要能读 system_tenant、两张令牌表及全部带
-- tenant_id 的业务表的全部行，对两条序列有 SELECT，对要前移的序列有 UPDATE；服务运行用的业务账号不需要这些权限。
-- 候选表从 pg_catalog 列出（对所有账号可见），不用 information_schema：后者只列出账号有权限的表与列，没有 SELECT 的
-- 自定义业务表会从候选里消失、被静默跳过。
--
-- 读不全时报错退出，不改序列（ON_ERROR_STOP）：
--   - 行级安全：候选表里有对当前账号生效的行级安全（row_security_active：开了 RLS 且当前账号不是表所有者、没有
--     BYPASSRLS、不是超级用户，或表设了 FORCE ROW LEVEL SECURITY）时报错，列出这些表。此时 MAX 只算策略允许的行，
--     被隐藏的高位编号（如 9001）漏算，序列推不到位，之后建租户会撞上已用编号。脚本不关闭、不绕过行级安全，换用表
--     所有者、BYPASSRLS 角色或超级用户执行。会话里 row_security 设为 off 时，受策略限制的查询本身报错，同样退出。
--   - 权限：读不到的表在取最大编号时报 permission denied；要前移的序列没有 UPDATE 时在任何 setval 之前报错。
-- 两条序列在同一个 DO 块里处理：先查可见性、读完全部最大编号与两条序列的状态、核对 UPDATE 权限，都通过后才 setval，
-- 任一检查失败时两条序列都不变。setval 不随事务回滚，放进同一事务并不能撤销已执行的那条，所以靠先查后改；检查通过后
-- 第二条 setval 仍可能因语句被取消、锁等待超时等失败，这时第一条已经生效，重新执行本脚本即可（只前移、可重复执行）。
-- 末尾的核对按同一候选重扫（同样先查行级安全），序列仍落后时报错。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f python/deploy/postgresql-after-import.sql
-- （e2e/python/run.sh --db postgresql 在导入后、启动服务前执行同一文件；e2e/python/test_tenant_sequence.py 与
-- python/tests/integration/test_tenant_sequence.py 核对原样导入、执行后、行级安全、序列权限不足与重复执行的结果。）

-- 推进：租户序列推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号（候选为普通表与分区表的父表，
-- 分区随父表一起读，列未删除、类型为 int8/int4/int2；pg_catalog 不按账号权限过滤）。令牌序列推到两张令牌表的最大
-- 编号：刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键（Java 9be291b8 两个 DO 的 @KeySequence），从未
-- 取号且两张表为空时保持原状（下一次仍取 1，不跳号）。
DO $$
DECLARE
  business_schema text := current_schema();
  t text;
  m bigint;
  hidden text;
  tenant_used bigint;
  token_used bigint;
  tenant_state record;
  token_state record;
  tenant_behind boolean;
  token_behind boolean;
BEGIN
  -- 分区随根表读取。递归沿 pg_inherits 追溯多级分区；业务 schema 里的分区若属于外部根表，下面的扫描会漏掉它的租户编号。
  WITH RECURSIVE partition_parents(child_oid, child_schema, parent_oid) AS (
    SELECT c.oid, c.relnamespace, i.inhparent
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_catalog.pg_inherits i ON i.inhrelid = c.oid
    WHERE n.nspname = business_schema
    UNION ALL
    SELECT p.child_oid, p.child_schema, i.inhparent
    FROM partition_parents p
    JOIN pg_catalog.pg_inherits i ON i.inhrelid = p.parent_oid
  )
  SELECT c.relname INTO t
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  JOIN partition_parents p ON p.child_oid = c.oid
  JOIN pg_catalog.pg_class root ON root.oid = p.parent_oid
  JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
  WHERE n.nspname = business_schema AND root.relnamespace <> c.relnamespace
    AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
    AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
  ORDER BY c.relname LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION '分区 %.% 的根表位于其它 schema，租户编号可能漏扫，未改序列', business_schema, t;
  END IF;

  -- 1. 行级安全：对当前账号生效时 MAX 读不全
  SELECT string_agg(name, ', ' ORDER BY name) INTO hidden FROM (
    SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
     WHERE n.nspname = business_schema AND c.relkind IN ('r', 'p')
       AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid)
       AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
       AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
       AND row_security_active(c.oid)
    UNION
    SELECT name FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token']) AS name
     WHERE row_security_active(format('%I.%I', business_schema, name))
  ) h;
  IF hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前账号 % 在这些表上受行级安全限制，读到的最大编号可能偏小，序列未改：%（用表所有者、BYPASSRLS 角色或超级用户执行，不要关闭行级安全）',
      current_user, hidden;
  END IF;

  -- 2. 已用编号与两条序列的状态（读不到的表或序列在这里报 permission denied）
  EXECUTE format('SELECT COALESCE(MAX(id), 0) FROM %I.system_tenant', business_schema) INTO tenant_used;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = business_schema AND c.relkind IN ('r', 'p')
             AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid)
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I.%I', business_schema, t) INTO m;
    tenant_used := GREATEST(tenant_used, m);
  END LOOP;
  EXECUTE format('SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_access_token), '
                 '(SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_refresh_token))', business_schema) INTO token_used;
  EXECUTE format('SELECT last_value, is_called FROM %I.system_tenant_seq', business_schema) INTO tenant_state;
  EXECUTE format('SELECT last_value, is_called FROM %I.system_oauth2_access_token_seq', business_schema) INTO token_state;
  -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身；不大于已用的编号时才推进
  tenant_behind := tenant_state.last_value < tenant_used OR (tenant_state.last_value = tenant_used AND NOT tenant_state.is_called);
  token_behind := token_state.last_value < token_used OR (token_state.last_value = token_used AND NOT token_state.is_called);

  -- 3. 要前移的序列先核对 UPDATE 权限，在任何 setval 之前失败
  IF tenant_behind AND NOT has_sequence_privilege(format('%I.system_tenant_seq', business_schema), 'UPDATE') THEN
    RAISE EXCEPTION 'system_tenant_seq 需要前移到 %，当前账号 % 没有该序列的 UPDATE 权限，两条序列都未改', tenant_used, current_user;
  END IF;
  IF token_behind AND NOT has_sequence_privilege(format('%I.system_oauth2_access_token_seq', business_schema), 'UPDATE') THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 需要前移到 %，当前账号 % 没有该序列的 UPDATE 权限，两条序列都未改', token_used, current_user;
  END IF;

  -- 4. 前移
  IF tenant_behind THEN
    PERFORM setval(format('%I.system_tenant_seq', business_schema), tenant_used);
  END IF;
  IF token_behind THEN
    PERFORM setval(format('%I.system_oauth2_access_token_seq', business_schema), token_used);
  END IF;
END
$$;

-- 核对：按与上面相同的候选重扫，两条序列的下一个值都应大于已用编号，否则报错退出（ON_ERROR_STOP）。
-- 结果以 NOTICE 输出：原样导入执行后租户一行为 next=173 used=172。
DO $$
DECLARE
  business_schema text := current_schema();
  t text;
  m bigint;
  hidden text;
  used bigint;
  next_value bigint;
  s record;
BEGIN
  SELECT string_agg(name, ', ' ORDER BY name) INTO hidden FROM (
    SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
     WHERE n.nspname = business_schema AND c.relkind IN ('r', 'p')
       AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid)
       AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
       AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
       AND row_security_active(c.oid)
    UNION
    SELECT name FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token']) AS name
     WHERE row_security_active(format('%I.%I', business_schema, name))
  ) h;
  IF hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前账号 % 在这些表上受行级安全限制，无法核对已用编号：%（用表所有者、BYPASSRLS 角色或超级用户执行，不要关闭行级安全）',
      current_user, hidden;
  END IF;

  EXECUTE format('SELECT COALESCE(MAX(id), 0) FROM %I.system_tenant', business_schema) INTO used;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = business_schema AND c.relkind IN ('r', 'p')
             AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid)
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I.%I', business_schema, t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  EXECUTE format('SELECT last_value, is_called FROM %I.system_tenant_seq', business_schema) INTO s;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_tenant_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_tenant_seq 的下一个值 % 不大于已用的租户编号 %', next_value, used;
  END IF;

  EXECUTE format('SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_access_token), '
                 '(SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_refresh_token))', business_schema) INTO used;
  EXECUTE format('SELECT last_value, is_called FROM %I.system_oauth2_access_token_seq', business_schema) INTO s;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_oauth2_access_token_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 的下一个值 % 不大于已用的令牌编号 %', next_value, used;
  END IF;
END
$$;
