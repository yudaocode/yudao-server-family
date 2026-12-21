"""统一加载 HTTP 黑盒用例。由各端 run.sh 在本轮隔离环境中调用。"""

import argparse
import fnmatch
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent

def modules(pattern):
    """默认永远只扫描公共目录。只有显式指定专用脚本时才允许加载部署检查。"""
    return sorted(p.stem for p in (ROOT / "tests").glob("test_*.py")
                  if fnmatch.fnmatchcase(p.name, pattern))


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


class HttpResult(unittest.TextTestResult):
    """按测试方法统计，多个 subTest 失败只影响一个用例。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = 0
        self.status = {}

    def startTest(self, test):
        super().startTest(test)
        self.status[test.id()] = "failed"

    def addSkip(self, test, reason):
        self.status[test.id()] = "skipped"
        super().addSkip(test, reason)

    def addSuccess(self, test):
        self.status[test.id()] = "passed"
        self.passed += 1
        super().addSuccess(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", nargs="?", choices=("rust", "go", "nodejs", "python", "dotnet", "php"))
    parser.add_argument("modules", nargs="*", help="限制到指定模块、类或方法")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--list", action="store_true", help="列出完整用例 ID，不连接服务")
    args = parser.parse_args()
    lang = args.language
    if not lang and not args.list:
        parser.error("请指定服务语言")
    paths = [ROOT / "tests", ROOT / "support", ROOT]
    names = args.modules or modules(args.pattern)
    if os.environ.get("E2E_NATIVE"):
        native = os.environ["E2E_NATIVE"]
        if (not lang or not native.isidentifier() or native in modules("test_*.py")
                or not (ROOT / lang / (native + ".py")).is_file() or os.environ.get("E2E_ONLY")):
            parser.error("--native 需要一个独立的部署检查模块，不能与 --only 同用")
        names = [native]
    if os.environ.get("E2E_ONLY"):
        names = os.environ["E2E_ONLY"].split(",")
        common = set(modules("test_*.py"))
        if any(name.split(".")[0] not in common or not all(k.isidentifier() for k in name.split(".")) for name in names):
            parser.error("--only 只接受公共测试 ID")
    if lang:
        local = ROOT / lang
        # 原生构建和部署检查由各语言启动脚本显式指定，不能覆盖公共同名模块。
        if not names and args.pattern != "test_*.py":
            names = sorted(p.stem for p in local.glob("*.py") if fnmatch.fnmatchcase(p.name, args.pattern))
        paths.append(local)
    sys.path[:0] = [str(p) for p in paths]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(names)
    if loader.errors:
        parser.error("\n".join(loader.errors))
    ids = [t.id() for t in cases(suite)]
    if not ids:
        parser.error(f"{lang} 没有匹配 {args.pattern} 的用例")
    if len(ids) != len(set(ids)):
        parser.error("发现重复用例 ID，请检查共享用例和专属模块的导入")
    if args.list:
        print(*ids, sep="\n")
        return 0
    if os.environ.get("E2E_FILE_HOST_MAP"):
        from php import storage_hosts
        storage_hosts.install(sys.modules)
    planned = len(ids)
    with tempfile.TemporaryDirectory(prefix="yudao-e2e-files-") as local:
        os.environ.setdefault("E2E_LOCAL_FILE_HOST_DIR", local)
        os.environ.setdefault("E2E_LOCAL_FILE_SERVER_DIR", local)
        result = unittest.TextTestRunner(verbosity=2, resultclass=HttpResult).run(suite)
    for name in ids:
        print("E2E_RESULT", result.status.get(name, "blocked"), name, sep="\t")
    sys.stdout.flush()
    executed = sum(result.status.get(name) in ("passed", "failed") for name in ids)
    skipped = sum(result.status.get(name) == "skipped" for name in ids)
    blocked = planned - executed - skipped
    rate = f"{result.passed / executed:.2%}" if executed else "—"
    print(f"方法统计：计划 {planned}，执行 {executed}，通过 {result.passed}，跳过 {skipped}，"
          f"阻塞 {blocked}，通过率 {rate}", file=sys.stderr)
    return 0 if result.wasSuccessful() and not blocked and executed else 1


if __name__ == "__main__":
    sys.exit(main())
