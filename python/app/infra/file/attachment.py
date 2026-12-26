"""下载响应，对应 Java FileTypeUtils#writeAttachment：类型按头部内容与文件名识别，内容本身是 SVG、HTML、XML 等可执行
脚本的类型时以内容为准；普通图片 inline，其它 attachment，可执行脚本的类型另加 `Content-Security-Policy: sandbox`。
流式输出，不设 Content-Length，不支持 Range（带 Range 也返回完整内容）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import BinaryIO

from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.infra.file import filetype
from app.infra.file.url import encode_url_path_segment

logger = logging.getLogger(__name__)

_CHUNK = 64 * 1024


def fallback_filename(filename: str) -> str:
    """FileTypeUtils#buildFallbackFilename：空时为 download；逐个 UTF-16 码元处理，`"` 与 `\\` 前加 `\\`，可打印 ASCII
    原样，其余换成 `_`（增补平面字符是两个 `_`）。"""
    if filename == "":
        return "download"
    out: list[str] = []
    for ch in filename:
        code = ord(ch)
        if ch in '"\\':
            out.append("\\" + ch)
        elif 0x20 <= code <= 0x7E:
            out.append(ch)
        elif code > 0xFFFF:
            out.append("__")
        else:
            out.append("_")
    return "".join(out)


def content_disposition(disposition_type: str, filename: str) -> str:
    """FileTypeUtils#buildContentDisposition：`类型;filename="退化文件名";filename*=UTF-8''编码文件名`（分号后没有空格）。"""
    return (
        f'{disposition_type};filename="{fallback_filename(filename)}";'
        f"filename*=UTF-8''{encode_url_path_segment(filename)}"
    )


def attachment_headers(filename: str, head: bytes) -> dict[str, str]:
    """按头部内容（至多 DETECT_LIMIT 字节）与文件名决定下载响应头。

    Java 的 `FileTypeUtils.writeAttachment` 通过 Spring `ResponseEntity` 写出媒体类型时会补
    `charset=UTF-8`，即使内容本身是图片或其它二进制类型。显式写入完整值，避免 Starlette
    根据媒体类型自行省略 charset，保持管理端和公共 E2E 的响应契约一致。
    """
    mime_type = filetype.detect(head, filename)
    content_type = filetype.detect(head, None)
    if not filetype.is_scriptable(mime_type) and filetype.is_scriptable(content_type):
        mime_type = content_type
    headers = {"Content-Type": f"{mime_type};charset=UTF-8", "X-Content-Type-Options": "nosniff"}
    if filetype.is_image(mime_type) and not filetype.is_scriptable(mime_type):
        headers["Content-Disposition"] = content_disposition("inline", filename)
    else:
        headers["Content-Disposition"] = content_disposition("attachment", filename)
        if filetype.is_scriptable(mime_type):
            headers["Content-Security-Policy"] = "sandbox"
    return headers


async def attachment_response(filename: str, content: BinaryIO, *, head_only: bool) -> StreamingResponse:
    """读取头部识别类型后流式输出全部内容；content 在输出结束、失败或客户端断开后关闭。head_only（HEAD 请求）时只给出
    响应头，不再读取其余内容。"""
    try:
        head = await asyncio.to_thread(content.read, filetype.DETECT_LIMIT)
        headers = await asyncio.to_thread(attachment_headers, filename, head)
    except BaseException:
        content.close()
        raise

    async def body() -> AsyncIterator[bytes]:
        try:
            if head_only:
                return
            if head:
                yield head
            while True:
                chunk = await asyncio.to_thread(content.read, _CHUNK)
                if not chunk:
                    return
                yield chunk
        except OSError as error:
            # 响应已经开始，只能中断输出
            logger.warning("输出文件中断", extra={"errorType": type(error).__name__})
            return
        finally:
            content.close()

    def close() -> None:
        with contextlib.suppress(OSError):
            content.close()

    return StreamingResponse(body(), status_code=200, headers=headers, background=BackgroundTask(close))
