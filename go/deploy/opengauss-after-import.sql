-- Go 服务部署到 openGauss 系数据库（openGauss、MogDB、GaussDB）时由部署方执行的序列校准，用途、执行时机、前提与失败后的
-- 处理同 postgresql-after-import.sql。这一系的内核没有 pg_class.relispartition、pg_partition_root，那份脚本执行不了。
-- 只前移序列、不改数据，可重复执行：导入根 sql/opengauss/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前执行一次。
--
-- 与 PostgreSQL 的差别：
--   - 分区记在 pg_partition，不在 pg_class 里，经父表就能读到全部行，不用另外排除。
--   - 行级访问控制的开关是表选项 enable_rowsecurity、force_rowsecurity，没有 BYPASSRLS，系统管理员不受策略限制。
--
-- 执行：gsql -v ON_ERROR_STOP=1 -d <库名> -U <账号> -f go/deploy/opengauss-after-import.sql

\set ON_ERROR_STOP on

-- 预检：账号看得到全部候选表的全部行、能改两条序列，否则报错退出（不改任何序列）。候选同下面两段：当前 schema 里带
-- 整数 tenant_id 列的表，另加 system_tenant 与两张令牌表的 id 列。
DO $$
DECLARE
  r record;
  problems text[] := ARRAY[]::text[];
  item text;
  seq oid;
BEGIN
  FOREACH item IN ARRAY ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = current_schema() AND c.relname = item AND c.relkind = 'r') THEN
      problems := problems || format('当前 schema（%s）里没有表 %s', current_schema(), item);
    END IF;
  END LOOP;
  FOR r IN SELECT c.oid AS rel, CAST(c.relname AS text) AS name,
                  EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                          WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
                            AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)) AS tenant_column,
                  c.relname IN ('system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token') AS id_column,
                  COALESCE(array_to_string(c.reloptions, ','), '') ~ 'enable_rowsecurity=(true|on)'
                    AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles
                                    WHERE rolname = current_user AND (rolsuper OR rolsystemadmin))
                    AND (array_to_string(c.reloptions, ',') ~ 'force_rowsecurity=(true|on)'
                         OR NOT pg_has_role(current_user, c.relowner, 'USAGE')) AS filtered
           FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind = 'r'
           ORDER BY 2 LOOP
    CONTINUE WHEN NOT (r.tenant_column OR r.id_column);
    IF r.id_column AND NOT has_column_privilege(r.rel, 'id', 'SELECT') THEN
      problems := problems || format('表 %s 的 id 列不能读（缺 SELECT 权限）', r.name);
    END IF;
    IF r.tenant_column AND NOT has_column_privilege(r.rel, 'tenant_id', 'SELECT') THEN
      problems := problems || format('表 %s 的 tenant_id 列不能读（缺 SELECT 权限）', r.name);
    END IF;
    IF r.filtered THEN
      problems := problems || format('表 %s 启用了行级访问控制，当前账号只看得到策略放行的行', r.name);
    END IF;
  END LOOP;
  FOREACH item IN ARRAY ARRAY['system_tenant_seq', 'system_oauth2_access_token_seq'] LOOP
    SELECT c.oid INTO seq FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema() AND c.relname = item AND c.relkind IN ('S', 'L');
    IF seq IS NULL THEN
      problems := problems || format('当前 schema（%s）里没有序列 %s', current_schema(), item);
    ELSE
      IF NOT has_sequence_privilege(seq, 'SELECT') THEN
        problems := problems || format('序列 %s 缺 SELECT 权限', item);
      END IF;
      IF NOT has_sequence_privilege(seq, 'UPDATE') THEN
        problems := problems || format('序列 %s 缺 UPDATE 权限', item);
      END IF;
    END IF;
  END LOOP;
  IF array_length(problems, 1) > 0 THEN
    RAISE EXCEPTION '部署账号 % 看不到完整的行集或改不了序列，未改动任何序列：%', current_user, array_to_string(problems, '；')
      USING HINT = '授予缺少的权限；启用了行级访问控制的表，改用表的所有者（未 FORCE 时）或系统管理员执行，'
                   '不要为此关闭策略。修好后完整重跑本脚本。';
  END IF;
END
$$;

-- 租户序列：推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind = 'r'
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身；不大于已用的编号时才推进
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_tenant_seq', used);
  END IF;
END
$$;

-- 令牌序列：刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键
DO $$
DECLARE
  used bigint;
  s record;
BEGIN
  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_oauth2_access_token_seq', used);
  END IF;
END
$$;

-- 核对：按与上面相同的候选重扫，两条序列的下一个值都应大于已用编号，否则报错退出。
-- 结果以 NOTICE 输出：原样导入执行后租户一行为 next=173 used=172。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  next_value bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind = 'r'
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_tenant_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_tenant_seq 的下一个值 % 不大于已用的租户编号 %', next_value, used;
  END IF;

  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_oauth2_access_token_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 的下一个值 % 不大于已用的令牌编号 %', next_value, used;
  END IF;
END
$$;
