# 宿主机服务共用的 S3、SFTP、FTP 夹具。由各语言 run.sh 引入，容器按本轮标签清理。
STORAGE_CONTAINERS=()
MINIO_IMAGE="minio/minio:RELEASE.2024-05-28T17-19-04Z"
SFTP_IMAGE="atmoz/sftp:latest"
FTP_IMAGE="delfer/alpine-ftp-server:latest"

cleanup_storage() {
  local name id
  for name in "${STORAGE_CONTAINERS[@]+"${STORAGE_CONTAINERS[@]}"}"; do
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
    [[ -n "$id" ]] || continue
    docker_cmd logs "$id" >"$RUN_DIR/${name#yudao-family-e2e-storage-}.log" 2>&1 || true
    if docker_cmd rm -f -v "$id" >/dev/null; then
      log "已删除容器 $name"
    else
      log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  rm -f "$RUN_DIR"/storage-*.env "$RUN_DIR/sftp-users.conf"
}
# 文件存储（--file-storage）：本轮专用的 MinIO、SFTP、FTP 容器，地址与凭据以 E2E_FILE_* 传给用例进程
FILE_STORAGE_ENV=()
# FTP 的控制端口与 5 个连续被动端口：6 个端口同时绑住确认都可用、互不重叠后放开，输出「控制端口 被动起点 被动终点」。
# 在 20000–32767 里随机取：低于 macOS 的临时端口（49152 起）与 Docker 随机映射分到的端口（本机实测在 6 万上下）
ftp_ports() {
  python3 -I - <<'PY'
import random
import socket

for _ in range(200):
    control, start = random.randrange(20000, 32768), random.randrange(20000, 32768 - 4)
    ports = [control, *range(start, start + 5)]
    if control in ports[1:]:
        continue
    held = []
    try:
        for port in ports:
            held.append(socket.socket())
            held[-1].bind(("127.0.0.1", port))
    except OSError:
        continue
    finally:
        for sock in held:
            sock.close()
    print(control, start, start + 4)
    break
else:
    raise SystemExit("200 次都没有找到可用的端口组合")
PY
}
mapped_port() { docker_cmd port "$1" "$2" | sed -n 's/^127\.0\.0\.1://p' | head -n 1; }
# 用法：storage_run <名称后缀> <docker run 的其余参数>；设置 STARTED_NAME。名称与标签都按本轮唯一，结束时由 cleanup
# 删除（先登记再创建，docker run 中途失败也能清理；不能在子 shell 里调用）
storage_run() {
  STARTED_NAME="yudao-family-e2e-storage-$1-$RUN_HEX"
  shift
  STORAGE_CONTAINERS+=("$STARTED_NAME")
  docker_cmd run -d --name "$STARTED_NAME" --label "$RUN_LABEL" "$@" >/dev/null
}
wait_tcp() {
  python3 -I - "$1" <<'PY'
import socket
import sys
socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2).close()
PY
}
start_file_storage() {
  local minio_user minio_pass sftp_pass ftp_pass minio sftp minio_port sftp_port ftp_port pasv_min pasv_max port
  minio_user="ak$(rand_hex 4)"; minio_pass="$(rand_hex 16)"; sftp_pass="$(rand_hex 12)"; ftp_pass="$(rand_hex 12)"
  (
    umask 077
    # MINIO_DOMAIN=localhost：bucket.localhost 解析到本机，虚拟主机风格可用
    printf 'MINIO_ROOT_USER=%s\nMINIO_ROOT_PASSWORD=%s\nMINIO_DOMAIN=localhost\n' "$minio_user" "$minio_pass" \
      >"$RUN_DIR/storage-minio.env"
    printf 'sftpuser:%s:::upload\n' "$sftp_pass" >"$RUN_DIR/sftp-users.conf"
  )
  chmod 644 "$RUN_DIR/sftp-users.conf"
  storage_run minio --env-file "$RUN_DIR/storage-minio.env" -p 127.0.0.1::9000 "$MINIO_IMAGE" server /data
  minio=$STARTED_NAME
  # SFTP：用户 sftpuser，chroot 后可写目录是 /upload（宿主上的 /home/sftpuser/upload）
  storage_run sftp -v "$RUN_DIR/sftp-users.conf:/etc/sftp/users.conf:ro" -p 127.0.0.1::22 "$SFTP_IMAGE"
  sftp=$STARTED_NAME
  # FTP：被动端口与宿主同号映射，ADDRESS=127.0.0.1。端口选好到 docker 绑定之间仍可能被别的进程占用：docker run 在
  # 绑定阶段失败（address already in use、port is already allocated）时删除这次建出的容器，换一组端口重试；
  # 其它启动错误与重试用尽都直接失败，日志写明是夹具端口分配失败，用例还没开始
  local ftp attempt ports ftp_id ftp_err="$RUN_DIR/ftp-run.err"
  ftp="yudao-family-e2e-storage-ftp-$RUN_HEX"
  STORAGE_CONTAINERS+=("$ftp")
  for attempt in 1 2 3 4 5; do
    ports="$(ftp_ports)" || fail "FTP 夹具端口分配失败：找不到互不重叠且都可用的控制端口与 5 个连续被动端口"
    read -r ftp_port pasv_min pasv_max <<<"$ports"
    (
      umask 077
      printf 'USERS=ftpuser|%s\nADDRESS=127.0.0.1\nMIN_PORT=%s\nMAX_PORT=%s\n' "$ftp_pass" "$pasv_min" "$pasv_max" \
        >"$RUN_DIR/storage-ftp.env"
    )
    if docker_cmd run -d --name "$ftp" --label "$RUN_LABEL" --env-file "$RUN_DIR/storage-ftp.env" \
      -p "127.0.0.1:$ftp_port:21" -p "127.0.0.1:$pasv_min-$pasv_max:$pasv_min-$pasv_max" "$FTP_IMAGE" \
      >/dev/null 2>"$ftp_err"; then
      break
    fi
    if ! grep -qE 'address already in use|port is already allocated' "$ftp_err"; then
      cat "$ftp_err" >&2
      fail "FTP 容器启动失败（不是端口冲突）"
    fi
    ftp_id="$(docker_cmd ps -aq --filter "name=^/${ftp}$" --filter "label=$RUN_LABEL")"
    [[ -z "$ftp_id" ]] || docker_cmd rm -f -v "$ftp_id" >/dev/null
    log "FTP 端口 ${ftp_port}、${pasv_min}-${pasv_max} 绑定冲突（第 ${attempt} 次），已删除该次容器：$(tail -n 1 "$ftp_err")"
    (( attempt < 5 )) || fail "FTP 夹具端口分配失败：连续 5 次端口绑定冲突，用例未开始"
  done
  minio_port="$(mapped_port "$minio" 9000/tcp)"; sftp_port="$(mapped_port "$sftp" 22/tcp)"
  [[ -n "$minio_port" && -n "$sftp_port" ]] || fail "取不到文件存储容器的映射端口"
  local deadline=$((SECONDS + 90))
  until [[ "$(http_status "http://127.0.0.1:$minio_port/minio/health/live")" == "200" ]]; do
    (( SECONDS < deadline )) || fail "MinIO 在 90 秒内没有就绪"
    sleep 1
  done
  for port in "$sftp_port" "$ftp_port"; do
    until wait_tcp "$port" 2>/dev/null; do
      (( SECONDS < deadline )) || fail "文件存储端口 $port 在 90 秒内没有就绪"
      sleep 1
    done
  done
  # 端口可连后 sshd、vsftpd 还要几秒完成初始化（生成主机密钥、建用户）
  sleep 3
  FILE_STORAGE_ENV=(
    E2E_FILE_S3_ENDPOINT="http://127.0.0.1:$minio_port" E2E_FILE_S3_VHOST_ENDPOINT="http://localhost:$minio_port"
    E2E_FILE_S3_ACCESS_KEY="$minio_user" E2E_FILE_S3_SECRET_KEY="$minio_pass"
    E2E_FILE_SFTP_HOST=127.0.0.1 E2E_FILE_SFTP_PORT="$sftp_port" E2E_FILE_SFTP_USER=sftpuser
    E2E_FILE_SFTP_PASSWORD="$sftp_pass" E2E_FILE_SFTP_BASE_PATH=/upload
    E2E_FILE_SFTP_CONTAINER="$sftp" E2E_FILE_SFTP_CONTAINER_ROOT=/home/sftpuser
    E2E_FILE_FTP_HOST=127.0.0.1 E2E_FILE_FTP_PORT="$ftp_port" E2E_FILE_FTP_USER=ftpuser
    E2E_FILE_FTP_PASSWORD="$ftp_pass" E2E_FILE_FTP_BASE_PATH=/ftp/ftpuser/e2e-abs E2E_FILE_FTP_RELATIVE_BASE_PATH=e2e-rel
  )
  log "文件存储容器已就绪：MinIO 127.0.0.1:${minio_port}，SFTP 127.0.0.1:${sftp_port}，FTP 127.0.0.1:${ftp_port}（被动 ${pasv_min}-${pasv_max}）"
}
