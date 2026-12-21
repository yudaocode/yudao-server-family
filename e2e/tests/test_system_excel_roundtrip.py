"""Excel 导出与用户导入的 HTTP E2E：经真实服务下载 xlsx 并解析，构造 xlsx 上传导入。

只用标准库：xlsx 是 zip 包，按 OOXML 读 sheet 名、共享字符串与单元格类型。
断言来源（Java 基线 9be291b8）：ExcelUtils.write/read、UserController#exportUserList/importExcel/importTemplate、
ConfigController、JobController、JobLogController、ApiAccessLogController、ApiErrorLogController 的 exportXxx。
"""

import io
import json
import re
import unittest
import urllib.parse
import urllib.request
import uuid
import zipfile
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from e2e_support import env, request, root_admin, run_sql
from test_auth_login import bearer, login
from support.workflow_fixtures import ok

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _column(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    index = 0
    for char in letters:
        index = index * 26 + ord(char) - ord("A") + 1
    return index - 1


def read_xlsx(content):
    """返回 (sheet 名列表, 第一个 sheet 的行)；单元格为 (类型, 值)：s 文本、n 数值。"""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        sheets = workbook.findall("m:sheets/m:sheet", _NS)
        names = [sheet.get("name") for sheet in sheets]
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        target = next(rel.get("Target") for rel in rels if rel.get("Id") == sheets[0].get(_REL))
        target = target.lstrip("/")
        path = target if target.startswith("xl/") else "xl/" + target
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            for item in ElementTree.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(text.text or "" for text in item.iter("{%s}t" % _NS["m"])))
        rows = []
        for row in ElementTree.fromstring(archive.read(path)).findall("m:sheetData/m:row", _NS):
            cells = {}
            for cell in row.findall("m:c", _NS):
                kind = cell.get("t")
                value = cell.find("m:v", _NS)
                if kind == "s":
                    cells[_column(cell.get("r"))] = ("s", shared[int(value.text)])
                elif kind == "inlineStr":
                    cells[_column(cell.get("r"))] = ("s", "".join(t.text or "" for t in cell.iter("{%s}t" % _NS["m"])))
                elif value is not None:
                    cells[_column(cell.get("r"))] = ("n", value.text)
            width = max(cells) + 1 if cells else 0
            rows.append([cells.get(index, ("", None)) for index in range(width)])
        return names, rows


def write_xlsx(header, rows, extra_sheets=()):
    """最小 xlsx：第一个 sheet 全部内联字符串，空串不写单元格；`extra_sheets` 为 (名称, 原始 sheetData 内容)。"""
    def cell(ref, value):
        return f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>' if value else ""

    def row_xml(number, values):
        cells = "".join(cell(chr(ord("A") + index) + str(number), value) for index, value in enumerate(values))
        return f'<row r="{number}">{cells}</row>'

    sheet_rows = "".join(row_xml(number + 1, values) for number, values in enumerate([header, *rows]))
    main = _NS["m"]
    sheets = [("用户列表", sheet_rows), *extra_sheets]
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    sheet_list = "".join(
        f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
        for index, (name, _) in enumerate(sheets, start=1)
    )
    sheet_rels = "".join(
        f'<Relationship Id="rId{index}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            f"{overrides}</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{main}" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheet_list}</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{sheet_rels}</Relationships>"
        ),
    }
    for index, (_, data) in enumerate(sheets, start=1):
        files[f"xl/worksheets/sheet{index}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{main}"><sheetData>{data}</sheetData></worksheet>'
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def upload_import(headers, content, query="", fields=None):
    boundary = "----e2e" + uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in (fields or {}).items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="users.xlsx"\r\n'
        "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n".encode()
        + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        env("E2E_BASE_URL") + "/admin-api/system/user/import" + query, data=b"".join(parts), method="POST",
        headers={**headers, "Content-Type": "multipart/form-data; boundary=" + boundary},
    )
    with _OPENER.open(req, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def dict_label(dict_type, value):
    rows = run_sql(
        f"SELECT label FROM system_dict_data WHERE dict_type = '{dict_type}' AND value = '{value}' AND deleted = 0;"
    )
    return rows[0][0]


IMPORT_HEADER = ["登录名称", "用户名称", "部门编号", "用户邮箱", "手机号码", "用户性别", "账号状态"]


class ExcelTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.root = bearer(ok(login())["accessToken"])

    def download(self, path, filename):
        status, headers, content = request("GET", path, headers=self.root, raw=True)
        self.assertEqual(status, 200, content[:200])
        self.assertEqual(headers["Content-Type"], "application/vnd.ms-excel;charset=UTF-8")
        self.assertEqual(
            headers["Content-Disposition"], "attachment;filename=" + urllib.parse.quote_plus(filename)
        )
        return read_xlsx(content)

    def test_user_export_and_infra_exports(self):
        names, rows = self.download("/admin-api/system/user/export-excel?pageNo=1&pageSize=1", "用户数据.xls")
        self.assertEqual(names, ["数据"])
        self.assertEqual(
            [value for _, value in rows[0]],
            ["用户编号", "用户名称", "用户昵称", "部门名称", "用户邮箱", "手机号码", "用户性别", "帐号状态",
             "最后登录IP", "最后登录时间"],
        )
        root = root_admin()
        total = int(run_sql(
            f"SELECT COUNT(*) FROM system_users WHERE tenant_id = {root['tenant_id']} AND deleted = 0;"
        )[0][0])
        self.assertEqual(len(rows) - 1, total, "导出不分页")
        admin = next(row for row in rows[1:] if row[1] == ("s", root["username"]))
        self.assertEqual(admin[0], ("s", str(root["user_id"])), "Long 写文本")
        self.assertEqual(admin[7], ("s", dict_label("common_status", "0")))
        self.assertEqual(admin[9][0], "n", "日期是数值单元格")

        for path, filename, first, width in [
            ("/admin-api/infra/config/export-excel?pageNo=1&pageSize=10", "参数配置.xls", "参数配置序号", 9),
            ("/admin-api/infra/job/export-excel?pageNo=1&pageSize=10", "定时任务.xls", "任务编号", 8),
            ("/admin-api/infra/job-log/export-excel?pageNo=1&pageSize=10", "任务日志.xls", "日志编号", 11),
            ("/admin-api/infra/api-access-log/export-excel?pageNo=1&pageSize=10", "API 访问日志.xls", "日志主键", 19),
            ("/admin-api/infra/api-error-log/export-excel?pageNo=1&pageSize=10", "API 错误日志.xls", "编号", 23),
        ]:
            with self.subTest(path=path):
                names, rows = self.download(path, filename)
                self.assertEqual(names, ["数据"])
                self.assertEqual(rows[0][0], ("s", first))
                self.assertEqual(len(rows[0]), width)

    def test_template_and_import(self):
        names, rows = self.download("/admin-api/system/user/get-import-template", "用户导入模板.xls")
        self.assertEqual(names, ["用户列表"])
        self.assertEqual([value for _, value in rows[0]], IMPORT_HEADER)
        self.assertEqual(rows[1][2], ("s", "1"))
        self.assertEqual(rows[1][5], ("s", dict_label("system_user_sex", "1")))

        username = "e2eimp" + uuid.uuid4().hex[:6]
        try:
            content = write_xlsx(
                IMPORT_HEADER,
                [
                    [username, "E2E 导入", "", "", "", dict_label("system_user_sex", "2"),
                     dict_label("common_status", "0")],
                    ["", "无名", "", "", "", "", ""],
                ],
            )
            body = upload_import(self.root, content, query="?updateSupport=1")
            data = ok(body)
            self.assertEqual(data["createUsernames"], [username])
            self.assertEqual(data["failureUsernames"], {"第 2 行": "username: 用户账号不能为空"})
            sex = run_sql(f"SELECT sex FROM system_users WHERE username = '{username}' AND deleted = 0;")
            self.assertEqual(sex, [["2"]])
            ok(login(username, "123456"))

            again = ok(upload_import(self.root, write_xlsx(IMPORT_HEADER, [[username, "再次"]]),
                                     fields={"updateSupport": "false"}))
            self.assertEqual(again["failureUsernames"], {username: "用户账号已经存在"})
        finally:
            run_sql(f"DELETE FROM system_users WHERE username = '{username}';")

    def test_malformed_second_sheet_rejects_whole_import(self):
        """第二个工作表结束标签不匹配：整体失败，第一个工作表的合法行也不写库（Java SAX 解析先失败）。"""
        username = "e2eatomic" + uuid.uuid4().hex[:6]
        broken = '<row r="1"><c r="A1" t="inlineStr"><is><t>登录名称</t></is></c></c>'
        content = write_xlsx(IMPORT_HEADER, [[username, "原子性"]], extra_sheets=[("坏表", broken)])
        try:
            body = upload_import(self.root, content, query="?updateSupport=true")
            self.assertEqual(body["code"], 500, body)
            self.assertEqual(
                run_sql(f"SELECT COUNT(*) FROM system_users WHERE username = '{username}';"), [["0"]]
            )
        finally:
            run_sql(f"DELETE FROM system_users WHERE username = '{username}';")
