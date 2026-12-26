# openGauss 5.0 的 gsql 不接受 psql 的 -f -，同样可以直接从标准输入读脚本。
# 参数为安装目录，生成的包装脚本挂载为容器内的 psql。
write_gsql_wrapper() {
  { printf '#!/bin/bash\nGSQL=%s/bin/gsql\n' "$1"; cat <<'SCRIPT'; } >"$RUN_DIR/psql"
args=()
while (( $# )); do
  if [[ "$1" == -f && "$2" == - ]]; then shift 2; continue; fi
  args+=("$1")
  shift
done
exec "$GSQL" -W "$PGPASSWORD" "${args[@]}"
SCRIPT
  chmod 755 "$RUN_DIR/psql"
}

start_opengauss() {
  write_gsql_wrapper /usr/local/opengauss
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
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  # 等入口脚本关掉初始化进程，避免建库期间重启。
  until docker_cmd exec -u opengauss "$CONTAINER_ID" sh -c 'test "$(cat /proc/1/comm)" = gaussdb' 2>/dev/null; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "openGauss 容器已退出"
    (( SECONDS < deadline )) || fail "openGauss 启动超时"
    sleep 1
  done
  import_opengauss opengauss /usr/local/opengauss
}

# MogDB、GaussDB、Vastbase 与 openGauss 同内核，镜像入口各不相同，统一直接用 gs_initdb 建实例。
# GAUSS_USER、GAUSS_BIN_HOME 由 configure_compatible_db 按产品给出。
start_gauss_product() {
  write_gsql_wrapper "$GAUSS_BIN_HOME"
  local GS_PASSWORD="$(pg_test_password)"
  export GS_PASSWORD
  # 口令写成普通文件：GaussDB 的 gs_initdb 会重复读取，进程替换的管道第二次读到空内容。
  # 初始化输出只留在容器内，Vastbase 会在其中打印自动生成的管理员口令。
  CONTAINER_ID="$(docker_cmd run -d --memory=2g --shm-size=512m --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --user "$GAUSS_USER" -e GS_PASSWORD -e GAUSSHOME="$GAUSS_BIN_HOME" -e PGDATA=/tmp/yddata \
    -e LD_LIBRARY_PATH="$GAUSS_BIN_HOME/lib" \
    -p 127.0.0.1::5432 -v "$RUN_DIR/psql:/usr/local/bin/psql:ro" "$@" --entrypoint bash "$DB_IMAGE" -ec '
      umask 077
      printf "%s\n" "$GS_PASSWORD" >/tmp/initial-password
      "$GAUSSHOME/bin/gs_initdb" -D "$PGDATA" --pwfile=/tmp/initial-password --nodename=yd -E UTF8 --locale=C \
        >/tmp/gs_initdb.log 2>&1 || { echo "gs_initdb 失败，退出码 $?"; exit 1; }
      rm -f /tmp/initial-password
      unset GS_PASSWORD
      # GaussDB 的配置文件叫 gaussdb.conf、gs_hba.conf。
      conf="$PGDATA/gaussdb.conf" hba="$PGDATA/gs_hba.conf"
      [[ -f "$conf" ]] || conf="$PGDATA/postgresql.conf"
      [[ -f "$hba" ]] || hba="$PGDATA/pg_hba.conf"
      printf "%s\n" "listen_addresses='"'*'"'" password_encryption_type=0 shared_buffers=64MB max_process_memory=2GB \
        max_connections=100 synchronous_commit=off >>"$conf"
      echo "host all all 0.0.0.0/0 md5" >>"$hba"
      for server in mogdb vastbase gaussdb; do
        [[ ! -x "$GAUSSHOME/bin/$server" ]] || exec "$GAUSSHOME/bin/$server" --single_node -D "$PGDATA"
      done
      echo "找不到数据库服务程序"
      exit 1
    ')"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5432/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  import_opengauss "$GAUSS_USER" "$GAUSS_BIN_HOME"
}

# 参数为容器内的管理员系统账号与安装目录。
import_opengauss() {
  local os_user="$1" admin=("$2/bin/gsql" -v ON_ERROR_STOP=1 -q) deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  until docker_cmd exec -u "$os_user" "$CONTAINER_ID" "${admin[@]}" -d postgres -c 'SELECT 1' >/dev/null 2>&1; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "$DB_PRODUCT 容器已退出"
    (( SECONDS < deadline )) || fail "$DB_PRODUCT 启动超时"
    sleep 1
  done
  if [[ "$DB_PRODUCT" != opengauss ]]; then
    # 口令经标准输入传递，不出现在命令行。
    docker_cmd exec -i -u "$os_user" "$CONTAINER_ID" "${admin[@]}" -d postgres >/dev/null <<SQL
CREATE USER $DB_USER WITH LOGIN PASSWORD '$DB_PASSWORD';
SQL
  fi
  docker_cmd exec -u "$os_user" "$CONTAINER_ID" "${admin[@]}" -d postgres \
    -c "CREATE DATABASE $DB_NAME OWNER $DB_USER ENCODING 'UTF8' DBCOMPATIBILITY 'PG' TEMPLATE template0"
  # 保持独立库时区与应用时区不同，验证删除审计时间的来源。
  docker_cmd exec -u "$os_user" "$CONTAINER_ID" "${admin[@]}" -d postgres -c "ALTER DATABASE $DB_NAME SET timezone TO 'UTC'"
  docker_cmd exec -u "$os_user" "$CONTAINER_ID" "${admin[@]}" -d "$DB_NAME" -c "GRANT ALL ON SCHEMA public TO $DB_USER"
  # GaussDB 自带 dual 视图，与 sql/tools/gaussdb/create_schema.sh 一样跳过脚本里建 dual 表的一段，其余原样导入。
  local filter=(cat)
  if [[ "$DB_PRODUCT" == gaussdb ]]; then filter=(sed '/^-- Table structure for dual$/,/^-- @formatter:on$/d'); fi
  (
    export PGPASSWORD="$DB_PASSWORD"
    "${filter[@]}" "$INIT_SQL" | docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" psql -X -h127.0.0.1 -U "$DB_USER" \
      -d "$DB_NAME" -q -v ON_ERROR_STOP=1 >"$RUN_DIR/import.log" 2>&1 || fail "$DB_PRODUCT 导入失败，见 $RUN_DIR/import.log"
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
