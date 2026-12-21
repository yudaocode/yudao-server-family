#!/usr/bin/env bash
# 由各语言 run.sh 加载。TiDB 镜像只有服务端，用共享网络空间的 MySQL 客户端执行初始化和夹具 SQL。
TIDB_CLIENT_ID=""

start_tidb() {
  local bootstrap="$RUN_DIR/tidb-init.sql" root_password deadline
  root_password="$(rand_hex 16)"
  # 在开放 TCP 监听前创建随机口令账号。只给容器内部的本地 root 开启密码认证。
  # TiDB 默认拒绝共享锁，升级成排他锁保证并发更新必须等待，不能用 noop 跳过锁。
  (
    umask 077
    cat >"$bootstrap" <<SQL
ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '$root_password';
CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER '$DB_USER'@'%' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL ON \`$DB_NAME\`.* TO '$DB_USER'@'%';
SQL
  )
  CONTAINER_ID="$(docker_cmd run -d --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --memory=1280m -e GOMAXPROCS=2 -p 127.0.0.1::3306 "$@" \
    -v "$bootstrap:/tidb-init.sql:ro" "$DB_IMAGE" -P 3306 --store=unistore --path=/tmp/tidb \
    --initialize-secure --initialize-sql-file=/tidb-init.sql --status-host=127.0.0.1)"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 3306/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  TIDB_CLIENT_ID="$(export MYSQL_ROOT_PASSWORD="$root_password"; docker_cmd run -d \
    --name "$CONTAINER_NAME-client" --label "$RUN_LABEL" --memory=128m --network "container:$CONTAINER_ID" \
    -e MYSQL_ROOT_PASSWORD --entrypoint sleep mysql:8.4 infinity)"
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  until (export MYSQL_PWD="$root_password"; docker_cmd exec -e MYSQL_PWD "$TIDB_CLIENT_ID" \
    mysql --protocol=TCP -h127.0.0.1 -uroot -e 'SET GLOBAL tidb_enable_shared_lock_promotion = ON') 2>/dev/null; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "TiDB 已退出"
    (( SECONDS < deadline )) || fail "TiDB 初始化超时"
    sleep 1
  done
  rm -f "$bootstrap"
  (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -i -e MYSQL_PWD "$TIDB_CLIENT_ID" \
    mysql --protocol=TCP -h127.0.0.1 -u"$DB_USER" --default-character-set=utf8mb4 "$DB_NAME" <"$INIT_SQL")
}

cleanup_tidb_client() {
  rm -f "$RUN_DIR/tidb-init.sql"
  if [[ -z "$TIDB_CLIENT_ID" ]]; then
    TIDB_CLIENT_ID="$(docker_cmd ps -aq --filter "name=^/${CONTAINER_NAME}-client$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
  fi
  if [[ -n "$TIDB_CLIENT_ID" ]]; then
    docker_cmd rm -fv "$TIDB_CLIENT_ID" >/dev/null || log "删除 TiDB 客户端容器失败"
  fi
}
