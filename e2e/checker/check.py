"""Check Family layout conventions against Git paths. Python 3.9+, no dependencies."""
import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANGS = {
    "rust": ("rust/{}/src", ".rs"),
    "go": ("go/internal/{}", ".go"),
    "nodejs": ("nodejs/src/{}", ".ts"),
    "python": ("python/app/{}", ".py"),
    "dotnet": ("dotnet/src/{}", ".cs"),
    "php": ("php/app/{}", ".php"),
}
RULES = {
    "FAM-DIR-001": ("auto", "9.1", "一级业务目录和框架目录应包含生产源码"),
    "FAM-DEP-001": ("assist", "9.2", "Framework 不应反向依赖 System 或 Infra"),
    "FAM-DIR-002": ("assist", "9.2", "核查 Framework 领域目录与实际装配"),
    "FAM-DIR-003": ("assist", "9.3", "核查 System、Infra 领域归属与语言例外"),
    "FAM-ENUM-001": ("auto", "9.3", "模块错误码文件归入本模块 enums"),
    "FAM-ENUM-002": ("auto", "9.2", "四个公共枚举在 common/enums 各自独立成文件"),
    "FAM-NAME-001": ("assist", "9.5", "核实 Java、Hutool 前缀是否属于内部兼容实现"),
    "FAM-E2E-001": ("assist", "9.4", "核查语言目录与公共 HTTP 用例重名"),
    "FAM-SIMPLE-001": ("manual", "5", "核对输入保障，删除重复检查时保留权限、事务与隔离边界"),
}
DOMAINS = {
    "framework": "common config web security db protection datapermission tenant redis captcha ip operatelog apilog dict excel job mq websocket sse",
    "system": "dept post tenant security permission social/provider sms mail job enums",
    "infra": "datasource job file/client codegen logger redis api enums",
}


def git_paths(root, *args):
    data = subprocess.check_output(["git", *args, "-z"], cwd=root)
    return set(data.decode().split("\0")) - {""}


# 只匹配本仓库已使用的静态导入形式。命中后仍须排除注释、测试和条件编译。
IMPORTS = {
    "rust": r"^\s*(?:pub\s+)?use\s+yudao_module_(system|infra)\b",
    "go": r'^[ \t]*(?:import\s+)?(?:[\w.]+\s+)?"yudao-server-family/go/internal/(system|infra)\b',
    "python": r"^\s*(?:from|import)\s+app\.(system|infra)\b",
    "nodejs": r"""\bfrom\s*['"](?:[.]+/|@/|src/)+(system|infra)/""",
    "dotnet": r"^\s*(?:global\s+)?using\s+Yudao\.Module\.(System|Infra)\b",
    "php": r"^\s*use\s+app\\(system|infra)\\",
}


def scan(paths, changed=None, root=ROOT):
    findings = []

    def report(rule, path, message):
        findings.append(dict(id=rule, path=path, mode=RULES[rule][0], message=message))

    scope = paths if changed is None else paths & changed
    for lang, (layout, ext) in LANGS.items():
        for module, domains in DOMAINS.items():
            base = layout.format(module.capitalize() if lang == "dotnet" else module) + "/"
            if changed is not None and not any(p.startswith(base) for p in changed):
                continue
            files = [p for p in paths if p.startswith(base) and p.endswith(ext)
                     and not p.endswith(("_test.go", ".spec.ts", ".test.ts", ".d.ts"))
                     and "/templates/" not in p and "/resources/" not in p]
            if not files:
                report("FAM-DIR-001", base, "缺少生产源码")
                continue
            dirs = {parent.as_posix().lower() for p in files for parent in Path(p[len(base):]).parents}
            for domain in domains.split():
                if lang == "go" and module == "infra" and domain == "file/client" and base + "file/client.go" in files:
                    continue
                if domain not in dirs:
                    report("FAM-DIR-002" if module == "framework" else "FAM-DIR-003",
                           base, f"未发现 {domain}/，核查是否同包实现或尚未接入")
            if module == "framework":
                enums = {re.sub("[-_]", "", Path(p).stem.lower()) for p in files
                         if Path(p[len(base):]).parent.as_posix().lower() == "common/enums"}
                for name in ("CommonStatus", "DateInterval", "Terminal", "UserType"):
                    if name.lower() not in enums:
                        report("FAM-ENUM-002", base, f"common/enums 缺少独立的 {name} 文件")
            for p in sorted(scope.intersection(files)):
                rel = Path(p[len(base):])
                if module == "framework" and (root / p).is_file() and not (root / p).is_symlink():
                    source = (root / p).read_text()
                    for match in re.finditer(IMPORTS[lang], source, re.MULTILINE):
                        line = source.count("\n", 0, match.start(1)) + 1
                        report("FAM-DEP-001", p, f"第 {line} 行导入 {match[1]}，检查反向依赖")
                if module != "framework" and re.fullmatch("error[-_]?code(constants)?", rel.stem, re.I):
                    if rel.parent.as_posix().lower() != "enums":
                        report("FAM-ENUM-001", p, "模块错误码应直接放到 enums/")
                if any(re.match("^(java(?!script)|hutool)", part, re.I) for part in rel.parts):
                    report("FAM-NAME-001", p, "核对语言规则中的兼容实现例外")
    shared = {Path(p).name for p in scope if p.startswith("e2e/tests/test_")}
    for p in sorted(paths):
        parts = p.split("/")
        if (p in scope or parts[-1] in shared) and len(parts) >= 3 and parts[0] == "e2e" and parts[1] in LANGS:
            if "e2e/tests/" + parts[-1] in paths and parts[-1].startswith("test_"):
                report("FAM-E2E-001", p, "与公共用例同名，请核查并合并")
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["validate", "list", "explain", "scan"])
    parser.add_argument("rule", nargs="?", choices=RULES)
    parser.add_argument("--diff", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if (args.action == "explain") != bool(args.rule) or (args.diff and args.action != "scan"):
        parser.error("explain 需要规则编号，--diff 仅用于 scan")
    doc = (ROOT / "AGENTS.md").read_text()
    errors = [key for key, (_, section, _) in RULES.items()
              if not re.search(r"^#{2,3} " + re.escape(section) + r"(?: |\. )", doc, re.M)]
    findings = []
    if args.action == "scan":
        untracked = git_paths(ROOT, "ls-files", "--others", "--exclude-standard")
        paths = (git_paths(ROOT, "ls-files", "--cached") - git_paths(ROOT, "ls-files", "--deleted")) | untracked
        changed = git_paths(ROOT, "diff", "--name-only", "--no-renames", "HEAD") | untracked if args.diff else None
        findings = scan(paths, changed)
    elif args.action in ("list", "explain"):
        findings = [dict(id=key, path="AGENTS.md §" + section, mode=mode, message=text)
                    for key, (mode, section, text) in RULES.items() if not args.rule or args.rule == key]
    ok = not errors and (args.action != "scan" or not any(f["mode"] == "auto" for f in findings))
    if args.json:
        print(json.dumps(dict(ok=ok, errors=errors, findings=findings), ensure_ascii=False, indent=2))
    else:
        for key in errors:
            print(key, "规则章节不存在")
        for f in findings:
            print(f["id"], f["mode"], f["path"], f["message"])
        print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
