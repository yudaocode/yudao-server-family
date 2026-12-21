# 瀚高 HGDB EE 6 的客户端默认连 5866，应用账号与镜像管理员分开。
start_highgo() {
  local POSTGRES_PASSWORD="$(pg_test_password)" deadline
  export POSTGRES_PASSWORD
  # 此版本入口给 initdb 写死了初始密码。只在新容器内改为读本轮口令，
  # 并保留只读安装目录的原有属主，避免递归复制整套程序。
  CONTAINER_ID="$(docker_cmd run -d --memory=768m --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    -e POSTGRES_PASSWORD -p 127.0.0.1::5866 "$@" --entrypoint bash "$DB_IMAGE" -ec '
      sed -i -e "/chown -R highgo:highgo \/opt/d" \
        -e "/echo .* > .{passwords_file}/c echo \"\$POSTGRES_PASSWORD\" > \$passwords_file" /usr/local/bin/docker-entrypoint.sh
      exec docker-entrypoint.sh postgres
    ')"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5866/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  local admin=(psql -X -h127.0.0.1 -Uhighgo -dhighgo -v ON_ERROR_STOP=1 -q)
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  (
    export PGPASSWORD="$POSTGRES_PASSWORD"
    until docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" "${admin[@]}" -c "SELECT 1" >/dev/null 2>&1; do
      [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "瀚高容器已退出"
      (( SECONDS < deadline )) || fail "瀚高启动超时"
      sleep 1
    done
    docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" "${admin[@]}" <<SQL
CREATE USER $DB_USER WITH PASSWORD '$DB_PASSWORD';
CREATE DATABASE $DB_NAME OWNER $DB_USER;
SQL
    export PGPASSWORD="$DB_PASSWORD"
    docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" psql -X -h127.0.0.1 -U "$DB_USER" -d "$DB_NAME" \
      -q -1 -v ON_ERROR_STOP=1 -f - <"$INIT_SQL" >"$RUN_DIR/import.log" 2>&1 || fail "瀚高导入失败，见 $RUN_DIR/import.log"
  )
}
