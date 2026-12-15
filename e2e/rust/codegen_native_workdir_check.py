"""codegen_native.sh 的本轮目录：--work-dir 是父目录，复制、同步与清理只作用于其中新建的本轮目录。

不连数据库、不编译：把真实的 codegen_native.sh 复制到临时的仓库布局里，两段 run.sh、接入脚本与 cargo 换成
只建出脚本要复制的文件的替身，按成功、成功且 --keep-work、失败三种结局各跑一遍，核对父目录里预置的
无关文件始终在、本轮目录是父目录下新建的子目录、只在成功且未要求保留时删除，以及默认父目录。

用法：python3 -I e2e/rust/codegen_native_workdir_check.py（不经 run.sh）
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "codegen_native.sh")

_RUN_SH = """#!/usr/bin/env bash
# 替身：第二段按 STUB_FAIL 决定成败
for arg in "$@"; do [[ "$arg" == codegen_native_crud.py && "${STUB_FAIL:-0}" == 1 ]] && exit 1; done
exit 0
"""

_APPLY = """import os, sys
for name in ("demoflag", "demoorder", "demoplain"):
    os.makedirs(os.path.join(sys.argv[2], "infra", "src", name), exist_ok=True)
    os.makedirs(os.path.join(sys.argv[2], "infra", "src", "entity"), exist_ok=True)
    open(os.path.join(sys.argv[2], "infra", "src", "entity", name + ".rs"), "w").close()
"""


def _executable(path, text):
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


class WorkDirTest(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="yudao-cg-workdir-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        e2e = os.path.join(self.root, "repo", "e2e", "rust")
        os.makedirs(e2e)
        os.makedirs(os.path.join(self.root, "repo", "rust", "infra"))
        shutil.copy(_SCRIPT, e2e)
        self.script = os.path.join(e2e, "codegen_native.sh")
        self.e2e = e2e
        _executable(os.path.join(e2e, "run.sh"), _RUN_SH)
        with open(os.path.join(e2e, "codegen_native_apply.py"), "w", encoding="utf-8") as file:
            file.write(_APPLY)
        bin_dir = os.path.join(self.root, "bin")
        os.makedirs(bin_dir)
        _executable(os.path.join(bin_dir, "cargo"), "#!/usr/bin/env bash\nexit 0\n")
        self.server = os.path.join(self.root, "yudao-server")
        _executable(self.server, "#!/usr/bin/env bash\nexit 0\n")
        self.path = bin_dir + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
        self.parent = os.path.join(self.root, "caller-dir")
        os.makedirs(self.parent)
        self.sentinel = os.path.join(self.parent, "keep-me.txt")
        with open(self.sentinel, "w", encoding="utf-8") as file:
            file.write("caller data")

    def run_script(self, *args, fail=False):
        environment = {"PATH": self.path, "HOME": self.root, "STUB_FAIL": "1" if fail else "0"}
        return subprocess.run(["bash", self.script, "--db", "mysql", "--server-bin", self.server, *args],
                              env=environment, capture_output=True, text=True, timeout=60, check=False)

    def runs(self, parent):
        return sorted(name for name in os.listdir(parent) if name.startswith("run."))

    def assert_caller_untouched(self):
        with open(self.sentinel, encoding="utf-8") as file:
            self.assertEqual(file.read(), "caller data")

    def test_success_removes_only_run_dir(self):
        result = self.run_script("--work-dir", self.parent)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_caller_untouched()
        self.assertEqual(self.runs(self.parent), [])
        self.assertEqual(sorted(os.listdir(self.parent)), ["keep-me.txt"])

    def test_keep_work_keeps_run_dir_inside_parent(self):
        first = self.run_script("--work-dir", self.parent, "--keep-work")
        second = self.run_script("--work-dir", self.parent, "--keep-work")
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr + second.stderr)
        self.assert_caller_untouched()
        runs = self.runs(self.parent)
        self.assertEqual(len(runs), 2)
        for run in runs:
            for name in ("demoflag", "demoorder", "demoplain"):
                generated = os.path.join(self.parent, run, "mysql", "generated")
                self.assertTrue(os.path.isfile(os.path.join(generated, f"entity_{name}.rs")))
                self.assertTrue(os.path.isdir(os.path.join(generated, name)))
            self.assertTrue(os.path.isdir(os.path.join(self.parent, run, "workspace", "rust")))

    def test_failure_keeps_run_dir_and_caller_files(self):
        result = self.run_script("--work-dir", self.parent, fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_caller_untouched()
        runs = self.runs(self.parent)
        self.assertEqual(len(runs), 1)
        self.assertIn(os.path.join(self.parent, runs[0]), result.stderr)

    def test_missing_parent_is_created_and_default_parent(self):
        nested = os.path.join(self.root, "new", "parent")
        result = self.run_script("--work-dir", nested, "--keep-work")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.runs(nested)), 1)
        result = self.run_script("--keep-work")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.runs(os.path.join(self.e2e, "target", "codegen-native"))), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
