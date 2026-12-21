#!/usr/bin/env python3
"""从固定 Java 的 system、infra 控制器源码生成 routes_gen.rs。

每条路由记下 @Tag.name、@Operation.summary 与 @ApiAccessLog 配置，即 ApiAccessLogFilter 记录
operate_module、operate_name、operate_type 与各开关的来源。解析规则与 Go 参照 gen_routes.go 一致。

    python3 gen_routes.py --java <yudao-boot-mini-jdk17 仓库根目录>
"""

import argparse
import os
import re
import sys

RE_TAG = re.compile(r'@Tag\(\s*name\s*=\s*"((?:[^"\\]|\\.)*)"')
RE_CLASS_MAP = re.compile(r'^@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)"\s*\)', re.M)
RE_MAPPING = re.compile(r"@(Get|Post|Put|Delete|Patch)Mapping(?:\(([^)]*)\))?")
RE_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
RE_SUMMARY = re.compile(r'@Operation\([^)]*?summary\s*=\s*"((?:[^"\\]|\\.)*)"')
RE_ACCESS_LOG = re.compile(r"@ApiAccessLog\(([^)]*)\)")
RE_SIGNATURE = re.compile(r"^\s{4}(public|protected|private)\s")
RE_ANNOTATION = re.compile(r"^\s{4}@")

OPERATE_TYPES = {"GET": 1, "CREATE": 2, "UPDATE": 3, "DELETE": 4, "EXPORT": 5, "IMPORT": 6, "OTHER": 0}


def fail(message):
    sys.exit(message)


def unescape(text):
    return text.replace('\\"', '"').replace("\\\\", "\\")


def split_args(args):
    """按顶层逗号拆分注解参数（忽略 {} 与字符串里的逗号）。"""
    parts, depth, quoted, start = [], 0, False, 0
    for i, ch in enumerate(args):
        if ch == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(args[start:i])
            start = i + 1
    parts.append(args[start:])
    return parts


def join_path(prefix, base, path):
    """Spring 合并类与方法的路径：各段之间补一个 /。"""
    result = prefix
    for part in (base, path):
        if not part:
            continue
        if not part.startswith("/"):
            part = "/" + part
        result = result.removesuffix("/") + part
    return result


def apply_access_log(file, route, args):
    for part in split_args(args):
        name, sep, value = part.partition("=")
        if not sep:
            fail(f"{file} @ApiAccessLog 参数无法解析：{args}")
        name, value = name.strip(), value.strip()
        if name == "enable":
            route["disabled"] = value == "false"
        elif name == "requestEnable":
            route["request_disabled"] = value == "false"
        elif name == "responseEnable":
            if value != "false":
                fail(f"{file} responseEnable={value} 生成器没有处理")
        elif name == "sanitizeKeys":
            route["sanitize_keys"] = [unescape(m.group(1)) for m in RE_STRING.finditer(value)]
        elif name == "operateType":
            first = value.strip("{} ").split(",")[0].strip()
            first = first[first.rfind(".") + 1:]
            if first not in OPERATE_TYPES:
                fail(f"{file} operateType={value} 无法识别")
            route["operate_type"] = OPERATE_TYPES[first]
        else:
            fail(f"{file} @ApiAccessLog({name}) 生成器没有处理")


def parse_method(file, prefix, base, module, block, class_tenant_ignore):
    mapping = RE_MAPPING.search(block)
    if mapping is None:
        if "@RequestMapping" in block:
            fail(f"{file} 方法级 @RequestMapping 生成器没有处理：{block}")
        return []
    method = mapping.group(1).upper()
    paths = [""]
    args = mapping.group(2) or ""
    if args.strip():
        if "method" in args or "params" in args or "consumes" in args:
            fail(f"{file} 映射参数生成器没有处理：{args}")
        paths = [m.group(1) for m in RE_STRING.finditer(args)]
    summary = RE_SUMMARY.search(block)
    if summary is None:
        fail(f"{file} 方法没有 @Operation(summary)：{block}")
    template = {"module": module, "name": unescape(summary.group(1)), "operate_type": -1,
                "disabled": False, "request_disabled": False, "sanitize_keys": [],
                "tenant_ignore": class_tenant_ignore or "@TenantIgnore" in block}
    access = RE_ACCESS_LOG.search(block)
    if access is not None:
        apply_access_log(file, template, access.group(1))
    return [{**template, "key": method + " " + join_path(prefix, base, path)} for path in paths]


def parse_controller(file):
    with open(file, encoding="utf-8") as f:
        text = f.read()
    class_at = text.find("public class ")
    if class_at < 0:
        fail(f"{file} 没有 public class")
    header = text[:class_at]
    if "/controller/app/" in file:
        prefix = "/app-api"
    elif "/controller/admin/" in file:
        prefix = "/admin-api"
    else:
        fail(f"{file} 不在 controller/admin 或 controller/app 下")
    tag = RE_TAG.search(header)
    if tag is None:
        fail(f"{file} 没有 @Tag")
    match = RE_CLASS_MAP.search(header)
    base = match.group(1) if match else ""
    if "@ApiAccessLog" in header:
        fail(f"{file} 有类级 @ApiAccessLog，生成器没有处理")
    routes, block = [], []
    for line in text[class_at:].split("\n"):
        signature = RE_SIGNATURE.match(line) is not None
        if RE_ANNOTATION.match(line) or (block and not signature):
            block.append(line)
        elif signature:
            routes += parse_method(file, prefix, base, unescape(tag.group(1)), "\n".join(block),
                                   "@TenantIgnore" in header)
            block = []
    return routes


def rust_str(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--java", required=True, help="固定 Java 仓库根目录")
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "routes_gen.rs"))
    options = parser.parse_args()
    files = []
    for module in ("yudao-module-system", "yudao-module-infra"):
        for root, _, names in os.walk(os.path.join(options.java, module, "src/main/java")):
            for name in names:
                path = os.path.join(root, name)
                if name.endswith("Controller.java") and "/controller/" in path:
                    files.append(path)
    files.sort()
    routes, seen = [], {}
    for file in files:
        for route in parse_controller(file):
            if route["key"] in seen:
                fail(f"重复路由 {route['key']}：{seen[route['key']]} 与 {file}")
            seen[route["key"]] = file
            routes.append(route)
    routes.sort(key=lambda r: r["key"].encode("utf-8"))
    lines = [
        "// 由 gen_routes.py 从 yudao-boot-mini-jdk17（system、infra 控制器）生成，不要手改。",
        "",
        "use super::routes::JavaRoute;",
        "",
        f"/// 键为「HTTP 方法 + 空格 + 含 /admin-api、/app-api 前缀的 Spring 路径模式」，按字节序排列，共 {len(routes)} 条。",
        "pub(super) static JAVA_ROUTES: &[(&str, JavaRoute)] = &[",
    ]
    for r in routes:
        keys = ", ".join(rust_str(k) for k in r["sanitize_keys"])
        lines.append(
            f"    ({rust_str(r['key'])}, JavaRoute {{ module: {rust_str(r['module'])}, name: {rust_str(r['name'])}, "
            f"operate_type: {r['operate_type']}, disabled: {str(r['disabled']).lower()}, "
            f"request_disabled: {str(r['request_disabled']).lower()}, sanitize_keys: &[{keys}], "
            f"tenant_ignore: {str(r['tenant_ignore']).lower()} }}),")
    lines += ["];", ""]
    with open(options.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"{len(files)} 个控制器，{len(routes)} 条路由", file=sys.stderr)


if __name__ == "__main__":
    main()
