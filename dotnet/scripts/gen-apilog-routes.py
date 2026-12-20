"""从固定 Java 的 system、infra 控制器源码生成 dotnet/src/Framework/ApiLog/ApiRoutes.g.cs：每条路由的
@Tag.name、@Operation.summary 与 @ApiAccessLog 配置（ApiAccessLogFilter 记录 operate_module、operate_name、
operate_type 与开关的来源）。解析规则与 Go 参照 go/internal/framework/apilog/gen_routes.go 相同，遇到没处理的写法
直接报错退出。Java 基线变化时重新生成，不手改。

    python3 dotnet/scripts/gen-apilog-routes.py <yudao-boot-mini-jdk17 仓库根目录>
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

RE_TAG = re.compile(r'@Tag\(\s*name\s*=\s*"((?:[^"\\]|\\.)*)"')
RE_CLASS_MAP = re.compile(r'^@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)"\s*\)', re.MULTILINE)
RE_MAPPING = re.compile(r"@(Get|Post|Put|Delete|Patch)Mapping(?:\(([^)]*)\))?")
RE_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
RE_SUMMARY = re.compile(r'@Operation\([^)]*?summary\s*=\s*"((?:[^"\\]|\\.)*)"')
RE_ACCESS_LOG = re.compile(r"@ApiAccessLog\(([^)]*)\)")
RE_SIGNATURE = re.compile(r"^\s{4}(public|protected|private)\s")
RE_ANNOTATION = re.compile(r"^\s{4}@")

OPERATE_TYPES = {"GET": 1, "CREATE": 2, "UPDATE": 3, "DELETE": 4, "EXPORT": 5, "IMPORT": 6, "OTHER": 0}
OUTPUT = Path(__file__).resolve().parent.parent / "src" / "Framework" / "ApiLog" / "ApiRoutes.g.cs"


class GenerateError(RuntimeError):
    pass


@dataclass(frozen=True)
class JavaRoute:
    key: str
    module: str
    name: str
    operate_type: int = -1
    disabled: bool = False
    request_disabled: bool = False
    sanitize_keys: tuple[str, ...] = field(default=())


def unescape(text: str) -> str:
    return text.replace('\\"', '"').replace("\\\\", "\\")


def split_args(args: str) -> list[str]:
    """按顶层逗号拆分注解参数（忽略 {} 与字符串里的逗号）。"""
    parts: list[str] = []
    depth, quoted, start = 0, False, 0
    for index, ch in enumerate(args):
        if ch == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(args[start:index])
            start = index + 1
    parts.append(args[start:])
    return parts


def join_path(prefix: str, base: str, path: str) -> str:
    """Spring 合并类与方法的路径：各段之间补一个 /。"""
    result = prefix
    for part in (base, path):
        if not part:
            continue
        if not part.startswith("/"):
            part = "/" + part
        result = result.removesuffix("/") + part
    return result


def apply_access_log(file: Path, route: JavaRoute, args: str) -> JavaRoute:
    for part in split_args(args):
        name, sep, value = part.partition("=")
        if not sep:
            raise GenerateError(f"{file} @ApiAccessLog 参数无法解析：{args}")
        name, value = name.strip(), value.strip()
        if name == "enable":
            route = replace(route, disabled=value == "false")
        elif name == "requestEnable":
            route = replace(route, request_disabled=value == "false")
        elif name == "responseEnable":
            if value != "false":
                raise GenerateError(f"{file} responseEnable={value} 生成器没有处理")
        elif name == "sanitizeKeys":
            keys = tuple(unescape(match.group(1)) for match in RE_STRING.finditer(value))
            route = replace(route, sanitize_keys=route.sanitize_keys + keys)
        elif name == "operateType":
            first = value.strip("{} ").split(",")[0].strip()
            first = first[first.rfind(".") + 1 :]
            if first not in OPERATE_TYPES:
                raise GenerateError(f"{file} operateType={value} 无法识别")
            route = replace(route, operate_type=OPERATE_TYPES[first])
        else:
            raise GenerateError(f"{file} @ApiAccessLog({name}) 生成器没有处理")
    return route


def parse_method(file: Path, prefix: str, base: str, module: str, block: str) -> list[JavaRoute]:
    mapping = RE_MAPPING.search(block)
    if mapping is None:
        if "@RequestMapping" in block:
            raise GenerateError(f"{file} 方法级 @RequestMapping 生成器没有处理：{block}")
        return []
    method = mapping.group(1).upper()
    paths = [""]
    args = mapping.group(2)
    if args is not None and args.strip():
        if "method" in args or "params" in args or "consumes" in args:
            raise GenerateError(f"{file} 映射参数生成器没有处理：{args}")
        paths = [match.group(1) for match in RE_STRING.finditer(args)]
    summary = RE_SUMMARY.search(block)
    if summary is None:
        raise GenerateError(f"{file} 方法没有 @Operation(summary)：{block}")
    template = JavaRoute(key="", module=module, name=unescape(summary.group(1)))
    access = RE_ACCESS_LOG.search(block)
    if access is not None:
        template = apply_access_log(file, template, access.group(1))
    return [replace(template, key=f"{method} {join_path(prefix, base, path)}") for path in paths]


def parse_controller(file: Path) -> list[JavaRoute]:
    text = file.read_text(encoding="utf-8")
    class_at = text.find("public class ")
    if class_at < 0:
        raise GenerateError(f"{file} 没有 public class")
    header = text[:class_at]
    posix = file.as_posix()
    if "/controller/app/" in posix:
        prefix = "/app-api"
    elif "/controller/admin/" in posix:
        prefix = "/admin-api"
    else:
        raise GenerateError(f"{file} 不在 controller/admin 或 controller/app 下")
    tag = RE_TAG.search(header)
    if tag is None:
        raise GenerateError(f"{file} 没有 @Tag")
    class_map = RE_CLASS_MAP.search(header)
    base = class_map.group(1) if class_map is not None else ""
    if "@ApiAccessLog" in header:
        raise GenerateError(f"{file} 有类级 @ApiAccessLog，生成器没有处理")
    routes: list[JavaRoute] = []
    block: list[str] = []
    for line in text[class_at:].split("\n"):
        if RE_ANNOTATION.match(line) or (block and not RE_SIGNATURE.match(line)):
            block.append(line)
        elif RE_SIGNATURE.match(line):
            routes.extend(parse_method(file, prefix, base, unescape(tag.group(1)), "\n".join(block)))
            block = []
    return routes


def cs_string(text: str) -> str:
    """C# 普通字符串字面量。"""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return f'"{escaped}"'


def render(routes: list[JavaRoute]) -> str:
    lines = [
        "// <auto-generated>",
        "// 由 dotnet/scripts/gen-apilog-routes.py 从 yudao-boot-mini-jdk17（system、infra 控制器）生成，不要手改。",
        "// 重建：python3 dotnet/scripts/gen-apilog-routes.py <yudao-boot-mini-jdk17 仓库根目录>",
        "// </auto-generated>",
        "",
        "namespace Yudao.Framework.ApiLog;",
        "",
        "internal static class ApiRoutes",
        "{",
        f"    /// <summary>键为「HTTP 方法 + 空格 + 含 /admin-api、/app-api 前缀的 Spring 路径模式」，共 {len(routes)} 条。</summary>",
        "    internal static readonly IReadOnlyDictionary<string, ApiLogRoute> All = new Dictionary<string, ApiLogRoute>(StringComparer.Ordinal)",
        "    {",
    ]
    for route in routes:
        args = [cs_string(route.module), cs_string(route.name)]
        if route.operate_type >= 0:
            args.append(f"OperateType: {route.operate_type}")
        if route.disabled:
            args.append("Disabled: true")
        if route.request_disabled:
            args.append("RequestDisabled: true")
        if route.sanitize_keys:
            args.append("SanitizeKeys: [" + ", ".join(cs_string(key) for key in route.sanitize_keys) + "]")
        lines.append(f"        [{cs_string(route.key)}] = new({', '.join(args)}),")
    lines += ["    };", "}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    java_root = Path(argv[1])
    files = sorted(
        path
        for module in ("yudao-module-system", "yudao-module-infra")
        for path in (java_root / module / "src/main/java").rglob("*Controller.java")
        if "/controller/" in path.as_posix()
    )
    routes: list[JavaRoute] = []
    seen: dict[str, Path] = {}
    for file in files:
        for route in parse_controller(file):
            if route.key in seen:
                raise GenerateError(f"重复路由 {route.key}：{seen[route.key]} 与 {file}")
            seen[route.key] = file
            routes.append(route)
    routes.sort(key=lambda route: route.key)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(routes), encoding="utf-8")
    print(f"{len(files)} 个控制器，{len(routes)} 条路由 → {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
