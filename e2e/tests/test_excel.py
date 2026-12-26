"""导出 Excel 与用户导入的 HTTP E2E（主实例）：响应头、工作表名、表头、单元格类型（Long 写文本、Integer 写数值、
LocalDateTime 写日期格式数值）、字典列写标签；@Valid 与无 @Valid 的分页校验、权限、访问日志的操作分类 EXPORT；
用户导入模板与导入（新增、更新、失败原因的顺序与文案、初始密码、禁用后吊销令牌、空表、缺文件、updateSupport）；
导入 CSV；导入请求的部件数、部件头、文件大小上限。

断言来源（Java 基线 9be291b8）：各 Controller 的 exportXxxExcel、ExcelUtils#write/read、DictConvert、JsonConvert、
各 RespVO 的 @ExcelProperty、UserController#importTemplate / importExcel、AdminUserServiceImpl#importUserList、
UserImportExcelVO、ErrorCodeConstants；application.yaml 的 spring.servlet.multipart、
GlobalExceptionHandler#maxUploadSizeExceededExceptionHandler。CSV 与三项上限另经固定 Java 服务实跑核对。
"""

import json
import re
import secrets
import time
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from e2e_support import create_admin, create_tenant, create_user, request, root_admin, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, bearer
from file_fixtures import multipart
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, error, granted_user, invalid, login_token, root_token, tag

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
MIB = 1024 * 1024
IMPORT_HEADERS = ["登录名称", "用户名称", "部门编号", "用户邮箱", "手机号码", "用户性别", "账号状态"]


def file_headers(headers):
    """导出响应的 Content-Type 与 Content-Disposition。ExcelUtils#write 在 Fesod 写出并刷新响应之后才设置这两个头，
    响应已提交，设置不生效：固定 Java 实跑的 15 个导出接口与导入模板都没有这两个头（chunked 传输）。"""
    return headers.get("Content-Type"), headers.get("Content-Disposition")


class Workbook:
    """解析导出的 xlsx：只有一个工作表；单元格为 ("s", 文本) / ("n", 数值) / ("d", 日期格式数值)，没有单元格或单元格没有值为 None。"""

    def __init__(self, content):
        archive = zipfile.ZipFile(BytesIO(content))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheets = workbook.findall("m:sheets/m:sheet", NS)
        assert len(sheets) == 1, sheets
        self.sheet = sheets[0].get("name")
        shared = [
            "".join(node.text or "" for node in item.iter("{%s}t" % NS["m"]))
            for item in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", NS)
        ]
        styles = ET.fromstring(archive.read("xl/styles.xml"))
        date_formats = {fmt.get("numFmtId") for fmt in styles.findall("m:numFmts/m:numFmt", NS)
                        if fmt.get("formatCode").replace("\\", "").lower() == "yyyy-mm-dd hh:mm:ss"}  # 反斜杠只是转义
        date_styles = {str(i) for i, xf in enumerate(styles.findall("m:cellXfs/m:xf", NS))
                       if xf.get("numFmtId") in date_formats}
        self.rows = []
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        for row in sheet.findall("m:sheetData/m:row", NS):
            cells = {}
            for cell in row.findall("m:c", NS):
                column = re.match(r"[A-Z]+", cell.get("r")).group(0)
                index = 0
                for char in column:
                    index = index * 26 + ord(char) - 64
                if cell.get("t") == "inlineStr":  # Java 的文本写在单元格里，不用共享字符串
                    cells[index - 1] = ("s", "".join(node.text or "" for node in cell.iter("{%s}t" % NS["m"])))
                    continue
                node = cell.find("m:v", NS)
                if node is None:
                    continue  # 值为 null 的列：Java 写只有样式、没有 <v> 的单元格
                value = node.text
                if cell.get("t") == "s":
                    cells[index - 1] = ("s", shared[int(value)])
                elif cell.get("s") in date_styles:
                    cells[index - 1] = ("d", float(value))
                else:
                    cells[index - 1] = ("n", float(value))
            width = max(cells) + 1 if cells else 0
            self.rows.append([cells.get(i) for i in range(width)])

    def header(self):
        return [cell[1] for cell in self.rows[0]]

    def data(self):
        return self.rows[1:]


def export(path, token=None, tenant_id=None, query=None, agent=None):
    """GET 导出接口：成功时断言响应头并返回工作簿；业务错误（JSON）时返回响应体。"""
    if query:
        path += "?" + urllib.parse.urlencode(query, doseq=True)
    headers = bearer(token or root_token(), tenant_id)
    if agent:
        headers["User-Agent"] = agent
    status, response_headers, payload = request("GET", "/admin-api" + path, headers=headers, raw=True)
    assert status == 200, status
    if response_headers.get("Content-Type", "").startswith("application/json"):
        return json.loads(payload)
    return response_headers, Workbook(payload)


def workbook(path, *args, **kwargs):
    result = export(path, *args, **kwargs)
    if isinstance(result, dict):
        raise AssertionError(f"{path} 应返回工作簿，实际返回业务码 {result.get('code')}")
    return result


def text(value):
    return ("s", value)


def dict_label(dict_type, value):
    """DictConvert：第一条值相同的字典数据的标签（含停用，按 sort 排序），找不到时为空串。"""
    rows = run_sql(f"SELECT label FROM system_dict_data WHERE dict_type = {sql_string(dict_type)} "
                   f"AND value = {sql_string(value)} AND deleted = b'0' ORDER BY sort, id LIMIT 1;")
    return rows[0][0] if rows else ""


def xlsx(rows, headers=IMPORT_HEADERS, sheet="Sheet1", size=None):
    """最小的 xlsx：行内字符串单元格；值为 None 时不写单元格。size 为文件总字节数，用不压缩的附件补齐。"""
    def column(index):
        name = ""
        index += 1
        while index:
            index, rest = divmod(index - 1, 26)
            name = chr(65 + rest) + name
        return name

    sheet_rows = []
    for r, values in enumerate([headers, *rows], start=1):
        cells = "".join(
            f'<c r="{column(c)}{r}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
            for c, value in enumerate(values) if value is not None)
        sheet_rows.append(f'<row r="{r}">{cells}</row>')
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="bin" ContentType="application/octet-stream"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(sheet_rows) + "</sheetData></worksheet>",
    }

    def build(padding=None):
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in parts.items():
                archive.writestr(name, content)
            if padding is not None:
                archive.writestr("xl/media/pad.bin", bytes(padding), zipfile.ZIP_STORED)
        return buffer.getvalue()

    if size is None:
        return build()
    content = build(size - len(build(0)))
    assert len(content) == size, len(content)
    return content


def pad_part_header(data, size):
    """把第一个部件的头补到 size 字节：Tomcat 从边界的下一行算起，含结尾的空行。"""
    start, end = data.index(b"\r\n") + 2, data.index(b"\r\n\r\n") + 2
    padding = size - (end - start) - len(b"X-Pad: \r\n\r\n")
    data = data[:end] + b"X-Pad: " + b"p" * padding + b"\r\n" + data[end:]
    assert data.index(b"\r\n\r\n") + 4 - start == size
    return data


def import_users(token, tenant_id, content=None, query="", fields=(), filename="users.xlsx", header_size=None, timeout=15):
    parts = list(fields)
    if content is not None:
        parts.insert(0, ("file", filename, content))
    content_type, data = multipart(parts or [("other", None, "x")])
    if header_size is not None:
        data = pad_part_header(data, header_size)
    headers = {**bearer(token, tenant_id), "Content-Type": content_type}
    return request("POST", "/admin-api/system/user/import" + query, headers=headers, data=data, timeout=timeout)


def operate_types(agent, count):
    """访问日志异步写入：轮询到条数够了为止（最多 10 秒），返回 operate_type 列表。"""
    deadline = time.time() + 10
    while True:
        rows = run_sql(f"SELECT operate_type FROM infra_api_access_log WHERE user_agent = {sql_string(agent)};")
        if len(rows) >= count or time.time() > deadline:
            return [row[0] for row in rows]
        time.sleep(0.2)


class UserExcelTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = create_tenant("e2e-excel-" + tag())
        self.admin_name = "exadm" + tag()
        self.admin_id = create_admin(self.tenant, self.admin_name, "pass1234")
        self.token = login_token(self.tenant, self.admin_name, "pass1234")

    def test_export_user(self):
        headers, book = workbook("/system/user/export-excel", self.token, self.tenant)
        self.assertEqual(file_headers(headers), (None, None))
        self.assertEqual(book.sheet, "数据")
        self.assertEqual(book.header(), ["用户编号", "用户名称", "用户昵称", "部门名称", "用户邮箱", "手机号码", "用户性别",
                                         "帐号状态", "最后登录IP", "最后登录时间"])
        self.assertEqual(len(book.data()), 1)
        row = book.data()[0]
        self.assertEqual(row[:3], [text(str(self.admin_id)), text(self.admin_name), text(self.admin_name)])
        self.assertEqual(row[3:6], [None, text(""), text("")], "部门为 null 时没有单元格，邮箱、手机是列默认的空串")
        self.assertEqual(row[6], text(dict_label("system_user_sex", "0")), "性别列默认 0：字典里找不到时写空串")
        self.assertEqual(row[7], text(dict_label("common_status", "0")))
        self.assertEqual(row[9][0], "d", row)
        # 筛选不到时只有表头；@Validated 的分页参数照常校验
        _, empty = workbook("/system/user/export-excel", self.token, self.tenant, {"username": "none" + tag()})
        self.assertEqual(len(empty.rows), 1)
        self.assertEqual(export("/system/user/export-excel", self.token, self.tenant, {"pageNo": "0"}),
                         invalid("页码最小值为 1"))
        # 没有权限
        plain = "explain" + tag()
        create_user(self.tenant, plain, "pass1234")
        plain_token = login_token(self.tenant, plain, "pass1234")
        self.assertEqual(export("/system/user/export-excel", plain_token, self.tenant), FORBIDDEN)
        # 模板只需登录
        headers, template = workbook("/system/user/get-import-template", plain_token, self.tenant)
        self.assertEqual(file_headers(headers), (None, None))
        self.assertEqual(template.sheet, "用户列表")
        self.assertEqual(template.header(), IMPORT_HEADERS)
        self.assertEqual(template.data(), [
            [text("yunai"), text("芋道"), text("1"), text("yunai@iocoder.cn"), text("15601691300"),
             text(dict_label("system_user_sex", "1")), text(dict_label("common_status", "0"))],
            [text("yuanma"), text("源码"), text("2"), text("yuanma@iocoder.cn"), text("15601701300"),
             text(dict_label("system_user_sex", "2")), text(dict_label("common_status", "1"))],
        ])
        status, _, payload = request("GET", "/admin-api/system/user/get-import-template",
                                     headers={"tenant-id": str(self.tenant)}, raw=True)
        self.assertEqual((status, json.loads(payload)), (200, UNAUTHORIZED))

    def user(self, username):
        rows = run_sql("SELECT nickname, status, IFNULL(email, 'NULL'), IFNULL(post_ids, 'NULL'), IFNULL(sex, 'NULL'), "
                       f"IFNULL(dept_id, 'NULL'), creator FROM system_users WHERE tenant_id = {self.tenant} "
                       f"AND username = {sql_string(username)} AND deleted = b'0';")
        return rows

    def test_import(self):
        suffix = tag()
        new_name, existing_name, bad_name = "impa" + suffix, "impb" + suffix, "impc" + suffix
        create_user(self.tenant, existing_name, "pass1234")
        existing_token = login_token(self.tenant, existing_name, "pass1234")
        male, enable, disable = dict_label("system_user_sex", "1"), dict_label("common_status", "0"), \
            dict_label("common_status", "1")
        content = xlsx([
            [new_name, "新用户A", None, f"{new_name}@example.com", None, male, enable],
            [" ", "空账号", None, None, None, None, None],
            [existing_name, "新昵称B", None, None, None, None, disable],
            [self.admin_name, None, None, None, None, None, disable],
            [bad_name, "坏邮箱", None, "bad", None, None, None],
            [bad_name, "坏手机", None, None, "123", None, None],
        ])
        body = import_users(self.token, self.tenant, content, query="?updateSupport=true")
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(body["data"]["createUsernames"], [new_name])
        self.assertEqual(body["data"]["updateUsernames"], [existing_name])
        self.assertCountEqual(list(body["data"]["failureUsernames"].items()), [
            ("第 2 行", "username: 用户账号不能为空"),  # 只有空白的单元格去空白后为 null
            (self.admin_name, "超级管理员或租户管理员账号不能禁用"),
            (bad_name, "mobile: 手机号格式不正确"),
        ], "LinkedHashMap：同名覆盖原因、位置不变")
        self.assertEqual(self.user(new_name), [["新用户A", "0", f"{new_name}@example.com", "[]", "1", "NULL",
                                                str(self.admin_id)]])
        login_token(self.tenant, new_name, "123456")  # 初始密码取 system.user.init-password
        self.assertEqual(self.user(existing_name)[0][:2], ["新昵称B", "1"])
        self.assertEqual(request("GET", "/admin-api/system/user/profile/get", headers=bearer(existing_token, self.tenant)),
                         UNAUTHORIZED, "导入禁用后吊销令牌")
        # updateSupport 缺省 false；multipart 文本字段也能传
        again = xlsx([[new_name, "改不了", None, None, None, None, None]])
        self.assertEqual(import_users(self.token, self.tenant, again)["data"]["failureUsernames"],
                         {new_name: "用户账号已经存在"})
        body = import_users(self.token, self.tenant, again, fields=[("updateSupport", None, "true")])
        self.assertEqual(body["data"]["updateUsernames"], [new_name], body)
        self.assertEqual(self.user(new_name)[0][0], "改不了")
        # updateSupport 传成文件部件时，Spring 先绑定并返回 Boolean 类型错误，不应按缺省 false 导入。
        source = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"
        target = "java.lang.Boolean"
        self.assertEqual(import_users(self.token, self.tenant, again, fields=[("updateSupport", "flag.txt", b"x")]), error(
            400,
            f"请求参数类型错误:Method parameter 'updateSupport': Failed to convert value of type '{source}' to required type '{target}'; "
            f"Cannot convert value of type '{source}' to required type '{target}' for property 'updateSupport': PropertyEditor "
            f"[org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '{source}'",
        ))
        # 只有表头、缺少文件、没有权限
        self.assertEqual(import_users(self.token, self.tenant, xlsx([])), error(1_002_003_004, "导入用户数据不能为空！"))
        self.assertEqual(import_users(self.token, self.tenant), SYSTEM_ERROR)
        plain = "imppl" + tag()
        create_user(self.tenant, plain, "pass1234")
        self.assertEqual(import_users(login_token(self.tenant, plain, "pass1234"), self.tenant, again), FORBIDDEN)

    def test_import_csv(self):
        # ExcelUtils#read 不指定类型，Fesod 按内容识别：不是 xlsx、xls 的按 CSV 读取
        suffix = tag()
        new_name, quoted_name, bom_name = "csva" + suffix, "csvb" + suffix, "csvc" + suffix
        header = ",".join(IMPORT_HEADERS) + "\r\n"
        female, disable = dict_label("system_user_sex", "2"), dict_label("common_status", "1")

        def import_csv(text_content):
            return import_users(self.token, self.tenant, text_content.encode("utf-8"), filename="users.csv")

        body = import_csv(header + f"{new_name},新用户A,,{new_name}@example.com,15601690009,{female},{disable}\r\n"
                          f'"{quoted_name}","a ""b"", c\nd",,,,,\r\n'
                          f"{self.admin_name},已存在,,,,,\r\n")
        self.assertEqual(body, {"code": 0, "msg": "", "data": {
            "createUsernames": [new_name, quoted_name], "updateUsernames": [],
            "failureUsernames": {self.admin_name: "用户账号已经存在"}}})
        self.assertEqual(self.user(new_name), [["新用户A", "1", f"{new_name}@example.com", "[]", "2", "NULL",
                                                str(self.admin_id)]], "性别、账号状态按字典标签转换")
        page = request("GET", "/admin-api/system/user/page?pageNo=1&pageSize=10&username=" + quoted_name,
                       headers=bearer(self.token, self.tenant))
        self.assertEqual([row["nickname"] for row in page["data"]["list"]], ['a "b", c\nd'], "引号内的逗号、引号、换行")
        # Excel 另存的「CSV UTF-8」带 BOM；只有表头
        body = import_csv("\ufeff" + header + f"{bom_name},名字,,,,,\r\n")
        self.assertEqual((body["code"], body["data"] and body["data"]["createUsernames"]), (0, [bom_name]), body)
        self.assertEqual(import_csv(header), error(1_002_003_004, "导入用户数据不能为空！"))

    def test_import_multipart_limits(self):
        # Tomcat 默认最多 50 个部件、部件头 512 字节；application.yaml 的 max-file-size 为 16MB。
        # 两侧都用能正常导入的 xlsx：等于上限时导入成功，超出时只可能因上限被拒绝。
        def fields(count):
            return [("other", None, "x")] * count

        for index, (name, allowed, rejected) in enumerate((
                ("部件数 50、51", {"fields": fields(49)}, {"fields": fields(50)}),
                ("部件头 512、513 字节", {"header_size": 512}, {"header_size": 513}),
                ("文件 16 MiB、多 1 字节", {"size": 16 * MIB}, {"size": 16 * MIB + 1}))):
            with self.subTest(name):
                username = f"lim{index}" + tag()

                def send(size=None, **options):
                    content = xlsx([[username, "上限", None, None, None, None, None]], size=size)
                    return import_users(self.token, self.tenant, content, timeout=60, **options)

                self.assertEqual(send(**rejected), error(400, "上传文件过大，请调整后重试"))
                self.assertEqual(self.user(username), [], "被拒绝的请求不导入用户")
                self.assertEqual(send(**allowed), {"code": 0, "msg": "", "data": {
                    "createUsernames": [username], "updateUsernames": [], "failureUsernames": {}}})


class ExportTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = str(root_admin()["tenant_id"])

    def check(self, path, sheet, header, query=None, agent=None):
        headers, book = workbook(path, query=query, agent=agent)
        self.assertEqual(file_headers(headers), (None, None))
        self.assertEqual(book.sheet, sheet)
        self.assertEqual(book.header(), header)
        for row in book.data():
            self.assertLessEqual(len(row), len(header))
        return book

    def test_dict_export_permissions(self):
        # Java 9be291b8：DictTypeController#export 要求 query，DictDataController#export 要求 export。
        types, data = "/system/dict-type/export-excel", "/system/dict-data/export-excel"
        for permission, allowed, denied in (("system:dict:query", types, data), ("system:dict:export", data, types)):
            with self.subTest(permission=permission):
                _, _, username, password = granted_user(self.tenant, [permission])
                token = login_token(self.tenant, username, password)
                workbook(allowed, token, self.tenant)
                self.assertEqual(export(denied, token, self.tenant), FORBIDDEN)

    def test_every_export_writes_headers_and_logs_export(self):
        agent = "e2e-excel-" + tag()
        cases = [
            ("/system/dict-type/export-excel", "数据", ["字典主键", "字典名称", "字典类型", "状态"]),
            ("/system/dict-data/export-excel", "数据",
             ["字典编码", "字典排序", "字典标签", "字典键值", "字典类型", "状态"]),
            ("/system/post/export-excel", "岗位列表", ["岗位序号", "岗位名称", "岗位编码", "岗位排序", "状态"]),
            ("/system/role/export-excel", "数据",
             ["角色序号", "角色名称", "角色标志", "角色排序", "角色状态", "数据范围"]),
            ("/system/tenant/export-excel", "数据", ["租户编号", "租户名", "联系人", "联系手机", "状态", "创建时间"]),
            ("/system/login-log/export-excel", "数据列表",
             ["日志主键", "日志类型", "用户账号", "登录结果", "登录 IP", "浏览器 UA", "登录时间"]),
            ("/system/operate-log/export-excel", "数据列表",
             ["日志编号", "操作人", "用户类型", "操作模块类型", "操作名", "操作模块业务编号"]),
            ("/system/sms-template/export-excel", "数据",
             ["编号", "短信签名", "开启状态", "模板编码", "模板名称", "模板内容", "备注", "短信 API 的模板编号", "短信渠道编号",
              "短信渠道编码", "创建时间"]),
            ("/system/sms-log/export-excel", "数据",
             ["编号", "短信渠道编号", "短信渠道编码", "模板编号", "模板编码", "短信类型", "短信内容", "短信参数",
              "短信 API 的模板编号", "手机号", "用户编号", "用户类型", "发送状态", "发送时间", "短信 API 发送结果的编码",
              "短信 API 发送失败的提示", "短信 API 发送返回的唯一请求 ID", "短信 API 发送返回的序号", "接收状态", "接收时间",
              "API 接收结果的编码", "API 接收结果的说明", "创建时间"]),
            ("/system/user/export-excel", "数据",
             ["用户编号", "用户名称", "用户昵称", "部门名称", "用户邮箱", "手机号码", "用户性别", "帐号状态", "最后登录IP",
              "最后登录时间"]),
            ("/infra/config/export-excel", "数据",
             ["参数配置序号", "参数分类", "参数名称", "参数键名", "参数键值", "参数类型", "是否可见", "备注", "创建时间"]),
            ("/infra/job/export-excel", "数据",
             ["任务编号", "任务名称", "任务状态", "处理器的名字", "处理器的参数", "CRON 表达式", "监控超时时间", "创建时间"]),
            ("/infra/job-log/export-excel", "数据",
             ["日志编号", "任务编号", "处理器的名字", "处理器的参数", "第几次执行", "开始执行时间", "结束执行时间", "执行时长",
              "任务状态", "结果数据", "创建时间"]),
            ("/infra/api-access-log/export-excel", "数据",
             ["日志主键", "链路追踪编号", "用户编号", "用户类型", "应用名", "请求方法名", "请求地址", "请求参数", "响应结果",
              "用户 IP", "浏览器 UA", "操作模块", "操作名", "操作分类", "开始请求时间", "结束请求时间", "执行时长", "结果码",
              "结果提示"]),
            ("/infra/api-error-log/export-excel", "数据",
             ["编号", "链路追踪编号", "用户编号", "用户类型", "应用名", "请求方法名", "请求地址", "请求参数", "用户 IP",
              "浏览器 UA", "异常发生时间", "异常名", "异常导致的消息", "异常导致的根消息", "异常的栈轨迹", "异常发生的类全名",
              "异常发生的类文件", "异常发生的方法名", "异常发生的方法所在行", "处理状态", "处理时间", "处理用户编号",
              "创建时间"]),
        ]
        for path, sheet, header in cases:
            with self.subTest(path=path):
                self.check(path, sheet, header, agent=agent)
        self.assertEqual(operate_types(agent, len(cases)), ["5"] * len(cases), "@ApiAccessLog(operateType = EXPORT)")

    def test_values_and_cell_types(self):
        # 参数配置：没有 @Valid（pageNo=0 照常导出）；布尔字典列按 String#valueOf 找标签
        book = self.check("/infra/config/export-excel", "数据",
                          ["参数配置序号", "参数分类", "参数名称", "参数键名", "参数键值", "参数类型", "是否可见", "备注", "创建时间"],
                          query={"key": "system.user.init-password", "pageNo": "0"})
        row = book.data()[0]
        self.assertEqual(row[:5], [text("2"), text("biz"), text("用户管理-账号初始密码"), text("system.user.init-password"),
                                   text("123456")])
        self.assertEqual(row[5:7], [text(dict_label("infra_config_type", "1")),
                                    text(dict_label("infra_boolean_string", "false"))])
        self.assertEqual(row[8][0], "d")
        # 定时任务：Long 为文本、Integer 为数值；@Valid 分页校验
        for row in self.check("/infra/job/export-excel", "数据",
                              ["任务编号", "任务名称", "任务状态", "处理器的名字", "处理器的参数", "CRON 表达式", "监控超时时间",
                               "创建时间"]).data():
            self.assertEqual((row[0][0], row[6][0], row[7][0]), ("s", "n", "d"), row)
        self.assertEqual(export("/infra/job/export-excel", query={"pageSize": "0"}), invalid("每页条数最小值为 1"))
        # 角色导出是 @Validated（分页接口没有 @Valid）
        self.assertEqual(export("/system/role/export-excel", query={"pageNo": "0"}), invalid("页码最小值为 1"))
        # API 错误日志：用户类型字典、处理用户编号（Java VO 是 Integer）写数值、处理时间为 null 时没有单元格
        url = "/e2e-excel/" + tag()
        run_sql("INSERT INTO infra_api_error_log (trace_id, user_id, user_type, application_name, request_method, "
                "request_url, request_params, user_ip, user_agent, exception_time, exception_name, exception_message, "
                "exception_root_cause_message, exception_stack_trace, exception_class_name, exception_file_name, "
                "exception_method_name, exception_line_number, process_status, process_user_id, tenant_id) VALUES "
                f"('t1', 9, 2, 'app', 'GET', {sql_string(url)}, '{{}}', '127.0.0.1', 'ua', '2024-01-02 03:04:05', "
                f"'E', 'm', 'r', 's', 'C', 'F', 'M', 12, 1, 7, {self.tenant});")
        _, book = workbook("/infra/api-error-log/export-excel", query={"requestUrl": url})
        row = book.data()[0]
        self.assertEqual(row[2:4], [text("9"), text(dict_label("user_type", "2"))])
        self.assertEqual(row[10][0], "d")
        self.assertAlmostEqual(row[10][1], 45293 + (3 * 3600 + 4 * 60 + 5) / 86400, places=9,
                               msg="2024-01-02 03:04:05 的 Excel 日期序列值")
        self.assertEqual(row[18:22], [("n", 12.0), text(dict_label("infra_api_error_log_process_status", "1")), None,
                                      ("n", 7.0)])
        # 短信日志的参数列按 JSON 写出
        template_id = str(900_000_000 + secrets.randbelow(100_000_000))
        log_id = run_sql("INSERT INTO system_sms_log (channel_id, channel_code, template_id, template_code, template_type, "
                         "template_content, template_params, api_template_id, mobile, send_status, receive_status) VALUES "
                         f"(1, 'DEBUG_DING_TALK', {template_id}, 'e2e', 1, '内容', '{{\"name\":\"芋艿\",\"n\":1}}', "
                         "'api', '13800138000', 0, 0); SELECT LAST_INSERT_ID();")[-1][0]
        _, book = workbook("/system/sms-log/export-excel", query={"templateId": template_id})
        rows = [row for row in book.data() if row[0] == text(log_id)]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][7], text('{"name":"芋艿","n":1}'))
        self.assertEqual(rows[0][10:12], [None, None], "用户编号、用户类型为 null 时没有单元格")


if __name__ == "__main__":
    unittest.main()
