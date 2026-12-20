"""文件路径与文件名的校验，对应 Java FilePathUtils 与用到的 hutool FileUtil 方法（用例见 tests/infra/file 的
Java 探针）。"""

from __future__ import annotations

from app.framework.common.exception import ServiceException
from app.infra.error_code import FILE_PATH_INVALID

# hutool FileNameUtil.SPECIAL_SUFFIX：按两段取的扩展名
_SPECIAL_SUFFIXES = ("tar.bz2", "tar.Z", "tar.gz", "tar.xz")


def _java_letter(ch: str) -> bool:
    """Character#isLetter(char)：只看一个 UTF-16 码元，增补平面字符的首个码元是代理项，不是字母。"""
    return ord(ch) <= 0xFFFF and ch.isalpha()


def is_path_valid(path: str) -> bool:
    """FilePathUtils#isPathValid：只接受安全的相对路径。不能以 `/`、`\\` 开头，不能含 `\\` 或 NUL，不能是盘符开头
    （第一个字符是 Character#isLetter 且第二个是 `:`），按 `/` 切分后不能有空段、`.`、`..`。Java 另用
    Paths.get(path).isAbsolute() 兜底，Unix 上只有 `/` 开头才是绝对路径、只有 NUL 抛 InvalidPathException，
    都已在前面排除。
    """
    if path.startswith(("/", "\\")) or "\\" in path or "\x00" in path:
        return False
    if len(path) >= 2 and _java_letter(path[0]) and path[1] == ":":
        return False
    return all(segment not in ("", ".", "..") for segment in path.split("/"))


def validate_file_name(name: str) -> None:
    """FilePathUtils#validateFileName：空串原样通过；否则必须是合法路径、不含 `/`，且等于 FileUtil.getName(name)。"""
    if name == "":
        return
    if not is_path_valid(name) or "/" in name or name != get_name(name):
        raise ServiceException.of(FILE_PATH_INVALID)


def is_directory_valid(directory: str | None) -> bool:
    """FilePathUtils#isDirectoryValid：null、空串或合法路径。"""
    return not directory or is_path_valid(directory)


def validate_path(path: str | None) -> None:
    """FilePathUtils#validatePath：null、空串或不合法时报「文件路径不正确」。"""
    if not path or not is_path_valid(path):
        raise ServiceException.of(FILE_PATH_INVALID)


def get_name(path: str) -> str:
    """hutool FileUtil.getName：去掉结尾的一个 `/` 或 `\\` 后，取最后一个分隔符之后的部分。"""
    end = len(path)
    if end == 0:
        return path
    if path[end - 1] in "/\\":
        end -= 1
    begin = max(path.rfind("/", 0, end), path.rfind("\\", 0, end)) + 1
    return path[begin:end]


def ext_name(name: str) -> str:
    """hutool FileUtil.extName：最后一个 `.` 之后的部分；倒数两段含 tar.gz 等时取两段；扩展名里有 `/`、`\\` 时
    为空串。"""
    index = name.rfind(".")
    if index < 0:
        return ""
    second = name.rfind(".", 0, index)
    start = second + 1 if second >= 0 else index
    for suffix in _SPECIAL_SUFFIXES:
        if suffix in name[start:]:
            return name[start:]
    ext = name[index + 1 :]
    if "/" in ext or "\\" in ext:
        return ""
    return ext
