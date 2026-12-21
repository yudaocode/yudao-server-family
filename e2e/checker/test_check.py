import unittest

from e2e.checker.check import LANGS, scan


class LayoutTest(unittest.TestCase):
    def test_languages_and_naming(self):
        for lang, (layout, ext) in LANGS.items():
            with self.subTest(lang=lang):
                prefix = layout.format("Framework" if lang == "dotnet" else "framework")
                paths = {prefix + "/common/enums/" + name + ext
                         for name in ("CommonStatus", "user_type", "date-interval", "Terminal")}
                self.assertFalse([f for f in scan(paths, paths) if f["mode"] == "auto"])
                removed = paths.pop()
                issues = scan(paths, {removed})
                self.assertEqual([f["id"] for f in issues if f["mode"] == "auto"], ["FAM-ENUM-002"])

    def test_error_code_and_templates(self):
        base = "rust/infra/src/"
        paths = {base + name for name in ("error_code.rs", "enums/error_code.rs", "templates/error_code.rs")}
        errors = [f["path"] for f in scan(paths, paths) if f["mode"] == "auto"]
        self.assertEqual(errors, [base + "error_code.rs"])

    def test_shared_case_in_either_direction(self):
        paths = {"e2e/tests/test_job.py", "e2e/go/test_job.py", "e2e/go/test_runner_env.py"}
        for name in paths:
            self.assertEqual(len(scan(paths, {name})), int(name.endswith("test_job.py")))

    def test_review_is_not_an_error(self):
        path = "go/internal/infra/java_compat.go"
        findings = scan({path}, {path})
        self.assertIn("FAM-NAME-001", [item["id"] for item in findings])
        self.assertTrue(all(item["mode"] == "assist" for item in findings))

    def test_removed_module(self):
        findings = scan(set(), {"dotnet/src/System/Auth/AuthService.cs"})
        self.assertEqual([item["id"] for item in findings], ["FAM-DIR-001"])

    def test_framework_imports(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        imports = {
            "rust": "use yudao_module_system::user;",
            "go": 'import "yudao-server-family/go/internal/infra/job"',
            "nodejs": "import { User } from '../../system/user';",
            "python": "from app.infra.job import repo",
            "dotnet": "using Yudao.Module.System.Auth;",
            "php": r"use app\infra\file\Service;",
        }
        with TemporaryDirectory() as tmp:
            for lang, text in imports.items():
                with self.subTest(lang=lang):
                    layout, ext = LANGS[lang]
                    base = layout.format("Framework" if lang == "dotnet" else "framework")
                    path = base + "/web/example" + ext
                    file = Path(tmp, path)
                    file.parent.mkdir(parents=True)
                    file.write_text("\n" + text)
                    issues = scan({path}, {path}, Path(tmp))
                    self.assertEqual([item["path"] for item in issues if item["id"] == "FAM-DEP-001"], [path])
