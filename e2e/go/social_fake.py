"""E2E 用的社交平台替身（只绑 127.0.0.1 随机端口），由 run.sh 启动，服务经 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求
改发到这里（Host 头保留平台域名）。只实现钉钉（新版）换码与取用户两个接口，供 test_system_social.py 驱动完整的社交
登录、绑定流程；不访问真实平台。

授权码约定：`ok-<用户标识>-<随机>` 换出 unionId 为 `<用户标识>` 的用户；`err-<随机>` 让换码接口返回平台错误（带一段
不应外泄的平台文案）。`GET /__e2e/calls?code=` 返回该授权码到达换码接口的次数，`GET /__e2e/last?code=` 返回该授权码
最后一次换码请求的 JSON 体（核对凭据）。

用法：python3 social_fake.py <端口文件>；就绪后把端口写进端口文件。
"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

LOCK = threading.Lock()
CALLS = {}
LAST = {}
TOKENS = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json;charset=UTF-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/__e2e/calls":
            with LOCK:
                self.reply(200, {"calls": CALLS.get(query["code"][0], 0)})
            return
        if url.path == "/__e2e/last":
            with LOCK:
                self.reply(200, LAST.get(query["code"][0]))
            return
        if url.path == "/v1.0/contact/users/me" and self.headers.get("Host") == "api.dingtalk.com":
            with LOCK:
                code = TOKENS.get(self.headers.get("x-acs-dingtalk-access-token", ""))
            if code is None:
                self.reply(401, {"code": "InvalidAuthentication", "message": "token 无效"})
                return
            user = code.split("-")[1]
            self.reply(200, {"nick": "钉钉用户" + user, "unionId": user, "openId": "open-" + user,
                             "avatarUrl": "https://static.example.com/" + user + ".png", "mobile": "13800000000",
                             "stateCode": "86"})
            return
        self.reply(404, {"code": "NotFound", "message": self.path})

    def do_POST(self):
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if url.path == "/v1.0/oauth2/userAccessToken" and self.headers.get("Host") == "api.dingtalk.com":
            code = body.get("code", "")
            with LOCK:
                CALLS[code] = CALLS.get(code, 0) + 1
                LAST[code] = body
            if not code.startswith("ok-"):
                self.reply(400, {"code": "invalidAuthCode", "message": "授权码无效 requestid=1.2.3.4 内部文案"})
                return
            token = "at-" + code
            with LOCK:
                TOKENS[token] = code
            self.reply(200, {"accessToken": token, "refreshToken": "rt-" + code, "expireIn": 7200,
                             "corpId": "corp-e2e"})
            return
        self.reply(404, {"code": "NotFound", "message": self.path})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    with open(sys.argv[1], "w") as port_file:
        port_file.write(str(server.server_address[1]))
    server.serve_forever()


if __name__ == "__main__":
    main()
