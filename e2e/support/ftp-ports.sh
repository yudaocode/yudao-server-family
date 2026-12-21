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
