# openGauss 5.0 的 gsql 不接受 psql 的 -f -，同样可以直接从标准输入读脚本。
start_opengauss() {
  cat >"$RUN_DIR/psql" <<'SCRIPT'
#!/bin/bash
args=()
while (( $# )); do
  if [[ "$1" == -f && "$2" == - ]]; then shift 2; continue; fi
  args+=("$1")
  shift
done
exec /usr/local/opengauss/bin/gsql -W "$PGPASSWORD" "${args[@]}"
SCRIPT
  chmod 755 "$RUN_DIR/psql"
  local GS_USERNAME="$DB_USER" GS_PASSWORD="$DB_PASSWORD" deadline
  export GS_USERNAME GS_PASSWORD
  # 5.0 默认的 SHA256 协议与 PostgreSQL 客户端不兼容。只在本轮独立容器中开启 MD5。
  CONTAINER_ID="$(docker_cmd run -d --memory=1500m --shm-size=512m --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    -e GS_USERNAME -e GS_PASSWORD -e GS_HOST_AUTH_METHOD=md5 -e LD_LIBRARY_PATH=/usr/local/opengauss/lib:/usr/lib \
    -e OTHER_PG_CONF='password_encryption_type=0\nshared_buffers=64MB\nmax_process_memory=2GB\nmax_connections=100\nsynchronous_commit=off' \
    -p 127.0.0.1::5432 -v "$RUN_DIR/psql:/usr/local/bin/psql:ro" "$@" --entrypoint bash "$DB_IMAGE" -ec '
      # 入口默认打印 gsql 命令行和初始口令，禁止落到 db.log。
      sed -i "/echo .*Execute SQL:/d" /var/lib/opengauss/entrypoint.sh
      exec /var/lib/opengauss/entrypoint.sh gaussdb
    ')"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5432/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  local admin=(/usr/local/opengauss/bin/gsql -v ON_ERROR_STOP=1 -q)
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  # 等入口脚本关掉初始化进程，避免建库期间重启。
  until docker_cmd exec -u opengauss "$CONTAINER_ID" sh -c 'test "$(cat /proc/1/comm)" = gaussdb' 2>/dev/null &&
    docker_cmd exec -u opengauss "$CONTAINER_ID" "${admin[@]}" -d postgres -c 'SELECT 1' >/dev/null 2>&1; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "openGauss 容器已退出"
    (( SECONDS < deadline )) || fail "openGauss 启动超时"
    sleep 1
  done
  docker_cmd exec -u opengauss "$CONTAINER_ID" "${admin[@]}" -d postgres \
    -c "CREATE DATABASE $DB_NAME OWNER $DB_USER ENCODING 'UTF8' DBCOMPATIBILITY 'PG' TEMPLATE template0"
  # 保持独立库时区与应用时区不同，验证删除审计时间的来源。
  docker_cmd exec -u opengauss "$CONTAINER_ID" "${admin[@]}" -d postgres -c "ALTER DATABASE $DB_NAME SET timezone TO 'UTC'"
  docker_cmd exec -u opengauss "$CONTAINER_ID" "${admin[@]}" -d "$DB_NAME" -c "GRANT ALL ON SCHEMA public TO $DB_USER"
  (
    export PGPASSWORD="$DB_PASSWORD"
    docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" psql -X -h127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -q -v ON_ERROR_STOP=1 \
      <"$INIT_SQL" >"$RUN_DIR/import.log" 2>&1 || fail "openGauss 导入失败，见 $RUN_DIR/import.log"
  )
}

# 5.0 没有 pg_sequences、pg_partition_root。只对刚导入的独立空库，按种子数据校准序列。
opengauss_after_import() {
  local query="$1" tables table sql="SELECT MAX(id) AS id FROM system_tenant"
  tables="$("$query" "SELECT table_name FROM information_schema.columns WHERE table_schema='public' AND column_name='tenant_id'")"
  for table in $tables; do
    sql+=" UNION ALL SELECT MAX(tenant_id) FROM \"$table\""
  done
  "$query" "SELECT setval('system_tenant_seq', used, true) FROM (SELECT MAX(id) AS used FROM ($sql) AS ids) AS tenants, system_tenant_seq WHERE used >= last_value"
  "$query" "SELECT setval('system_oauth2_access_token_seq', used, true) FROM (SELECT GREATEST((SELECT MAX(id) FROM system_oauth2_access_token), (SELECT MAX(id) FROM system_oauth2_refresh_token)) AS used) AS tokens, system_oauth2_access_token_seq WHERE used >= last_value"
}
