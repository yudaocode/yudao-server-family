# 独立的 OceanBase CE MySQL 租户。应用用户名在 URL 中附加 %40test，夹具经 obclient 指定同一租户。
start_oceanbase() {
  cat >"$RUN_DIR/mysql" <<'SCRIPT'
#!/bin/bash
args=()
for arg in "$@"; do
  case "$arg" in
    -u*@*) ;;
    -u*) arg="$arg@test" ;;
  esac
  args+=("$arg")
done
exec obclient -A -P2881 "${args[@]}"
SCRIPT
  chmod 755 "$RUN_DIR/mysql"
  local OB_SYS_PASSWORD OB_TENANT_PASSWORD MYSQL_ROOT_PASSWORD deadline
  OB_SYS_PASSWORD="$(rand_hex 16)"
  OB_TENANT_PASSWORD="$(rand_hex 16)"
  MYSQL_ROOT_PASSWORD="$OB_TENANT_PASSWORD"
  export OB_SYS_PASSWORD OB_TENANT_PASSWORD MYSQL_ROOT_PASSWORD
  # 对齐 MySQL 在 Linux 上的表名大小写规则。该变量仅能在创建租户时设置。
  local TENANT_VARIABLES="lower_case_table_names=0,ob_tcp_invited_nodes='%'"
  export TENANT_VARIABLES
  # OceanBase CE 的 mini 规格仍需保留 observer 的有效内存配置，否则健康检查会失败。
  # 生产部署不读取本夹具；当宿主机可用内存不足时仍应记录环境阻塞，不把启动失败算作通过。
  CONTAINER_ID="$(docker_cmd run -d --ulimit nofile=65536:65536 --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    -e TENANT_VARIABLES -e MODE=mini -e OB_MEMORY_LIMIT=6G -e OB_SYSTEM_MEMORY=1G -e OB_TENANT_NAME=test \
    -e OB_TENANT_MEMORY_SIZE=3G -e OB_TENANT_MIN_CPU=2 -e OB_TENANT_LOG_DISK_SIZE=2G \
    -e OB_SYS_PASSWORD -e OB_TENANT_PASSWORD -e MYSQL_ROOT_PASSWORD \
    -p 127.0.0.1::2881 -v "$RUN_DIR/mysql:/usr/local/bin/mysql:ro" "$@" --entrypoint bash "$DB_IMAGE" -ec '
      sed -i "s|eval .*create_tenant_cmd.*|\$create_tenant_cmd --variables=\$TENANT_VARIABLES|" /root/boot/start.sh
      /usr/sbin/sshd
      exec /root/boot/start.sh
    ')"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 2881/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  (
    export MYSQL_PWD="$OB_TENANT_PASSWORD"
    until docker_cmd exec -e MYSQL_PWD "$CONTAINER_ID" mysql -h127.0.0.1 -uroot -e 'SELECT 1' >/dev/null 2>&1; do
      [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "OceanBase 容器已退出"
      (( SECONDS < deadline )) || fail "OceanBase 租户启动超时"
      sleep 2
    done
    docker_cmd exec -i -e MYSQL_PWD "$CONTAINER_ID" mysql -h127.0.0.1 -uroot <<SQL
-- 并发测试主动持锁超过默认的 10 秒。
SET GLOBAL time_zone='+00:00';
SET GLOBAL ob_query_timeout=90000000;
CREATE DATABASE $DB_NAME CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER '$DB_USER'@'%' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL ON $DB_NAME.* TO '$DB_USER'@'%';
SQL
    export MYSQL_PWD="$DB_PASSWORD"
    docker_cmd exec -i -e MYSQL_PWD "$CONTAINER_ID" mysql -h127.0.0.1 -u"$DB_USER" --default-character-set=utf8mb4 \
      "$DB_NAME" <"$INIT_SQL" >"$RUN_DIR/import.log" 2>&1 || fail "OceanBase 导入失败，见 $RUN_DIR/import.log"
  )
  # 数据源 API 使用真实登录名，只有连接 URL 才将 @ 编码成 %40。
  DB_USER+="@test"
}
