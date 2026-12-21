# 金仓 PG 模式沿用 PostgreSQL 的连接和夹具。各语言在注册清理钩子后调用 start_kingbase，
# 按本轮 CONTAINER_ID 清理。额外的 docker run 参数用于容器网络等部署配置。
kingbase_image() {
  case "$(docker_cmd version --format '{{.Server.Arch}}')" in
    arm64) echo kingbase_v009r001c001b0025_single_arm:v1 ;;
    amd64) echo kingbase_v009r001c001b0025_single_x86:v1 ;;
    *) fail "请指定当前架构的金仓镜像" ;;
  esac
}

start_kingbase() {
  # ksql 使用 KINGBASE_PASSWORD，公共夹具通过 psql 和 PGPASSWORD 执行 SQL。
  cat >"$RUN_DIR/psql" <<'SCRIPT'
#!/bin/sh
export KINGBASE_PASSWORD="$PGPASSWORD"
exec ksql -w "$@"
SCRIPT
  chmod 755 "$RUN_DIR/psql"
  CONTAINER_ID="$(
    export DB_USER DB_PASSWORD
    docker_cmd run -d --memory 1200m \
      --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
      -e DB_MODE=pg -e ENABLE_CI=no -e DB_USER -e DB_PASSWORD \
      -p 127.0.0.1::54321 -v "$RUN_DIR/psql:/usr/local/bin/psql:ro" "$@" "$DB_IMAGE"
  )"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 54321/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  # 镜像默认 test 库为 SQL_ASCII，按字节计算字段长度，中文种子数据会超长。
  local deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  local client=(psql -X -h 127.0.0.1 -U "$DB_USER" -At -q -v ON_ERROR_STOP=1)
  (
    export PGPASSWORD="$DB_PASSWORD"
    until docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" "${client[@]}" -d test -c "SELECT 1" >/dev/null 2>&1; do
      [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "金仓容器已退出"
      (( SECONDS < deadline )) || fail "金仓启动超时"
      sleep 1
    done
    docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" "${client[@]}" -d test \
      -c "CREATE DATABASE $DB_NAME ENCODING 'UTF8' TEMPLATE template0"
    docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" "${client[@]}" -d "$DB_NAME" -f - \
      <"$INIT_SQL" >"$RUN_DIR/import.log" 2>&1 || fail "金仓导入失败，见 $RUN_DIR/import.log"
  )
}
