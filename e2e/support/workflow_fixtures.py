"""跨模块业务流程共用的响应检查和文件上传。"""

import json
import urllib.request
import uuid

from e2e_support import env

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ok(body):
    assert body["code"] == 0, body
    return body["data"]


def as_id(value):
    return int(value)


def upload(headers, name, content, directory=None):
    boundary = "----e2e" + uuid.uuid4().hex
    parts = []
    if directory is not None:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="directory"\r\n\r\n{directory}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n".encode() + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        env("E2E_BASE_URL") + "/admin-api/infra/file/upload", data=b"".join(parts), method="POST",
        headers={**headers, "Content-Type": "multipart/form-data; boundary=" + boundary},
    )
    with _OPENER.open(req, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f8cfc0f01f0005000101ff89993d1d0000000049454e44ae426082"
)
