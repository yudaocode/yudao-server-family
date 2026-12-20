"""邮件的地址判定、收件人列与标题、参数名的处理（规则同 Go 参照 `system/mail/email.go`、`service.go`）。"""

from __future__ import annotations

import re

from app.framework.common.util.json import JsonValue
from app.framework.common.util.text import trim_blank
from app.system.notify.params import format_notify_template_content, parse_template_content_params

# Hutool 5.8.48 RegexPool.EMAIL（PatternPool.EMAIL 带 CASE_INSENSITIVE、没有 UNICODE_CASE，只按 ASCII 忽略大小写）：
# 不用 re.IGNORECASE（Python 按 Unicode 折叠，`ſ`、开尔文符号会匹配 s、k），把字符类里的 a-z 写成 a-zA-Z。
# 正则原文取自 Hutool（Mulan PSL v2，见同目录 NOTICE）。
_ATOM = "[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]"
_EMAIL = re.compile(
    f"(?:{_ATOM}+(?:\\.{_ATOM}+)*"
    '|"(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21\\x23-\\x5b\\x5d-\\x7f]|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])*")'
    "@(?:(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?"
    "|\\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?"
    "|[a-zA-Z0-9-]*[a-zA-Z0-9]:(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21-\\x5a\\x53-\\x7f]"
    "|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])+)\\])"
)

# MailSendServiceImpl#formatMailTitle 的替换链（依次替换，不是一次性替换）
_TITLE_ENTITIES = (
    ("&amp;", "&"),
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&quot;", '"'),
    ("&#39;", "'"),
    ("&nbsp;", " "),
)


def is_email(value: str) -> bool:
    """Hutool Validator.isEmail：整串匹配 RegexPool.EMAIL。"""
    return _EMAIL.fullmatch(value) is not None


def split_mails(text: str | None) -> list[str] | None:
    """StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、去掉首尾空白（Hutool StrUtil.trim）并丢弃空项。"""
    if text is None:
        return None
    return [item for item in (trim_blank(part) for part in text.split(",")) if item]


def join_mails(mails: list[str]) -> str:
    """StringListTypeHandler#setNonNullParameter：按逗号连接。"""
    return ",".join(mails)


def parse_title_and_content_params(title: str, content: str) -> list[str]:
    """MailTemplateServiceImpl#parseTemplateTitleAndContentParams：标题的参数名（可重复）在前，再接内容里标题没有的
    参数名（内容内部同样去重）。"""
    params = parse_template_content_params(title)
    for param in parse_template_content_params(content):
        if param not in params:
            params.append(param)
    return params


def format_mail_title(title: str, params: dict[str, JsonValue] | None) -> str:
    """MailSendServiceImpl#formatMailTitle：替换参数后按 Java 的替换链反转义 HTML 实体（不解析 HTML）：`&amp;lt;` 先变成
    `&lt;` 再变成 `<`。"""
    formatted = format_notify_template_content(title, params)
    for entity, text in _TITLE_ENTITIES:
        formatted = formatted.replace(entity, text)
    return formatted


class MailSet:
    """LinkedHashSet<String>：保持首次出现的顺序，只收 Validator.isEmail 合法的地址。"""

    def __init__(self) -> None:
        self.items: list[str] = []
        self._seen: set[str] = set()

    def add(self, mail: str | None) -> None:
        if mail is not None and mail not in self._seen and is_email(mail):
            self._seen.add(mail)
            self.items.append(mail)

    def add_all(self, mails: list[str | None] | None) -> None:
        for mail in mails or ():
            self.add(mail)
