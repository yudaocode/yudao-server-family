# Oracle Free 单实例启动器。只供 Python E2E 使用，应用用户和脚本均为本轮随机生成。
start_oracle() {
  local oracle_password="$(rand_hex 16)" deadline
  ORACLE_SERVICE="FREEPDB1"
  ORACLE_SYSTEM_PASSWORD="$oracle_password"
  export ORACLE_SERVICE ORACLE_SYSTEM_PASSWORD
  CONTAINER_ID="$(docker_cmd run -d \
    --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --shm-size=1g \
    -e "ORACLE_PASSWORD=$ORACLE_SYSTEM_PASSWORD" \
    -p 127.0.0.1::1521 \
    -v "$INIT_SQL:/tmp/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE")"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 1521/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  [[ -n "$DB_PORT" ]] || fail "取不到 Oracle 映射端口"
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  local probe_output
  until probe_output="$(docker_cmd exec -i "$CONTAINER_ID" sqlplus -L -s /nolog 2>/dev/null <<SQL || true
CONNECT system/${ORACLE_SYSTEM_PASSWORD}@//localhost:1521/${ORACLE_SERVICE}
WHENEVER SQLERROR EXIT SQL.SQLCODE
SELECT 1 FROM dual;
EXIT;
SQL
)" && printf '%s\n' "$probe_output" | grep -Eq '(^|[[:space:]])1([[:space:]]|$)'; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID" 2>/dev/null)" == true ]] || fail "Oracle 容器已退出"
    (( SECONDS < deadline )) || fail "Oracle 在 ${DB_TIMEOUT_SECONDS} 秒内没有就绪"
    sleep 2
  done
  docker_cmd exec -i "$CONTAINER_ID" sqlplus -L -s /nolog >"$RUN_DIR/import.log" 2>&1 <<SQL \
    || { cat "$RUN_DIR/import.log" >&2; fail "Oracle 导入失败，见 $RUN_DIR/import.log"; }
CONNECT system/${ORACLE_SYSTEM_PASSWORD}@//localhost:1521/${ORACLE_SERVICE}
WHENEVER SQLERROR EXIT SQL.SQLCODE
ALTER SESSION SET CONTAINER=${ORACLE_SERVICE};
CREATE USER ${DB_USER} IDENTIFIED BY ${DB_PASSWORD} QUOTA UNLIMITED ON USERS;
GRANT CONNECT, RESOURCE TO ${DB_USER};
CONNECT ${DB_USER}/${DB_PASSWORD}@//localhost:1521/${ORACLE_SERVICE}
SET DEFINE OFF
@/tmp/ruoyi-vue-pro.sql
EXIT;
SQL
  log "$(docker_cmd exec -i "$CONTAINER_ID" sqlplus -L -s /nolog <<SQL | tr '\n' ' '
CONNECT system/${ORACLE_SYSTEM_PASSWORD}@//localhost:1521/${ORACLE_SERVICE}
SET HEADING OFF FEEDBACK OFF
SELECT banner FROM v\$version WHERE banner LIKE 'Oracle%';
EXIT;
SQL
)"
}
