"""文件配置管理（FileConfigController，PHP 阶段 9：不含 /test、上传与下载）。

e2e/go/test_infra_file.py 的 FileConfigTest 照常运行（run_tests.py 只排除依赖文件客户端的用例）；这里补 PHP 专属的
断言：排除掉的主配置互斥（不经上传）、库里 config 的解析、请求 config 的 hutool 转换、修改时按库里 storage 解析。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- FileConfigServiceImpl：createFileConfig 的 master=false；updateFileConfig 用库里原有的 storage 解析 config，
  但 updateById 写入请求的 storage；updateFileConfigMaster 先全部置否再置是；deleteFileConfigList 先 selectByIds
- FileConfigDO.FileClientConfigTypeHandler：按 `@class` 取配置类，不认识时按最后一个 `.` 之后的类名兼容老包路径，
  都取不到时读该行的查询失败（系统异常）；字段经 hutool JSONUtil.toBean 转换
- JsonUtils.parseObject2（hutool JSONUtil.toBean）的字段转换：Java 实跑探针见 php/tests/fixtures/infra/file/
"""

import unittest

from e2e_support import run_sql, sql_string
from test_system_admin import api, error, ok, tag

SYSTEM_ERROR = error(500, "系统异常")
CONFIG_NOT_EXISTS = error(1_001_006_000, "文件配置不存在")
CONFIG_DELETE_MASTER = error(1_001_006_001, "该文件配置不允许删除，原因：它是主配置，删除会导致无法上传文件")

CLASS_PREFIX = "cn.iocoder.yudao.module.infra.framework.file.core.client."
DB_CLASS = CLASS_PREFIX + "db.DBFileClientConfig"
FTP_CLASS = CLASS_PREFIX + "ftp.FtpFileClientConfig"
S3_CLASS = CLASS_PREFIX + "s3.S3FileClientConfig"

_STATE = {}


def config_call(method, endpoint, payload=None, **query):
    return api(method, "/infra/file-config" + endpoint, payload, query=query or None)


def create_config(name, storage, config, remark=None):
    created = config_call("POST", "/create", {"name": name, "storage": storage, "config": config, "remark": remark})
    assert created["code"] == 0, created
    return created["data"]


def master_ids():
    return [int(row[0]) for row in run_sql(
        "SELECT id FROM infra_file_config WHERE master = b'1' AND deleted = b'0' ORDER BY id;")]


def insert_raw(name, storage, config_text, master=False):
    """直接写库（模拟历史数据或其它版本写入的 config），返回编号。"""
    run_sql("INSERT INTO infra_file_config (name, storage, remark, master, config, creator, updater) VALUES "
            f"({sql_string(name)}, {storage}, NULL, b'{1 if master else 0}', {sql_string(config_text)}, '1', '1');")
    return int(run_sql(f"SELECT MAX(id) FROM infra_file_config WHERE name = {sql_string(name)};")[0][0])


def stored(config_id):
    """库里的 (storage, master, deleted, config)：bit 列按数字取，config 按十六进制取回（mysql -B 会转义反斜杠）。"""
    storage, master, deleted, config = run_sql(
        "SELECT storage, master + 0, deleted + 0, HEX(config) FROM infra_file_config "
        f"WHERE id = {config_id};")[0]
    return storage, master, deleted, bytes.fromhex(config).decode("utf-8")


def setUpModule():
    _STATE["original_master"] = master_ids()


def tearDownModule():
    run_sql("UPDATE infra_file_config SET master = b'0' WHERE deleted = b'0';")
    for master in _STATE.get("original_master", []):
        run_sql(f"UPDATE infra_file_config SET master = b'1' WHERE id = {master};")


class FileConfigPhpTest(unittest.TestCase):
    maxDiff = None

    def test_update_master_is_exclusive(self):
        first = create_config("e2e-php 主配置甲 " + tag(), 1, {"domain": "http://a.example"})
        second = create_config("e2e-php 主配置乙 " + tag(), 1, {"domain": "http://b.example"})
        self.assertEqual(config_call("PUT", "/update-master", id=999_999_999), CONFIG_NOT_EXISTS)
        self.assertEqual(config_call("PUT", "/update-master", id=first), ok(True))
        self.assertEqual(master_ids(), [first])
        self.assertEqual(config_call("PUT", "/update-master", id=second), ok(True))
        self.assertEqual(master_ids(), [second])
        self.assertEqual(config_call("GET", "/get", id=first)["data"]["master"], False)
        # 主配置不能删；不存在的目标切换失败时原主配置不变
        self.assertEqual(config_call("DELETE", "/delete", id=second), CONFIG_DELETE_MASTER)
        self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{first},{second}"), CONFIG_DELETE_MASTER)
        self.assertEqual((stored(first)[2], stored(second)[2]), ("0", "0"))
        # 参数错误先于存在校验；缺 id 报 400
        self.assertEqual(config_call("PUT", "/update-master")["code"], 400)
        self.assertEqual(master_ids(), [second])

    def test_request_config_conversion(self):
        # hutool JSONUtil.toBean：数字、字符串、布尔按字段类型转换，未知键与 @class 忽略（Java 探针实跑的期望）
        config_id = create_config("e2e-php 转换 " + tag(), 11, {
            "@class": "x.Other", "basePath": "/", "domain": "http://a.example", "host": 1e2, "port": " 21 ",
            "username": True, "password": {"k": [1, "中"]}, "mode": "Passive", "extra": 1})
        got = config_call("GET", "/get", id=config_id)["data"]["config"]
        self.assertEqual(list(got.items()), [
            ("@class", FTP_CLASS), ("basePath", "/"), ("domain", "http://a.example"), ("host", "100.0"), ("port", 21),
            ("username", "true"), ("password", '{"k":[1,"中"]}'), ("mode", "Passive")])
        self.assertEqual(stored(config_id)[3],
                         '{"@class":"' + FTP_CLASS + '","basePath":"/","domain":"http://a.example","host":"100.0",'
                         '"port":21,"username":"true","password":"{\\"k\\":[1,\\"中\\"]}","mode":"Passive"}')
        # 端口：0x 十六进制、越界取低 32 位、全角数字；空白为 null 时报 port 不能为空；无法解析按系统异常
        base = {"basePath": "/", "domain": "http://a.example", "host": "h", "username": "u", "password": "p", "mode": "m"}
        for port, expected in (("0x10", 16), (2147483648, -2147483648), ("０", 0), ("21.7", 21), (True, 1)):
            with self.subTest(port=port):
                created = create_config("e2e-php 端口 " + tag(), 11, {**base, "port": port})
                self.assertEqual(config_call("GET", "/get", id=created)["data"]["config"]["port"], expected)
        self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 11, "config": {**base, "port": " "}}),
                         error(400, "请求参数不正确:port 不能为空"))
        for port in ("abc", "1e2", {"a": 1}, [1]):
            with self.subTest(port=port):
                self.assertEqual(config_call("POST", "/create", {"name": "x", "storage": 11,
                                                                 "config": {**base, "port": port}}), SYSTEM_ERROR)
        # Boolean：hutool 真值表，其余为 false；S3 的 endpoint 等只校验非 null，空串可以
        s3 = create_config("e2e-php S3 " + tag(), 20, {
            "endpoint": "", "bucket": "", "accessKey": "", "accessSecret": "",
            "enablePathStyleAccess": "是", "enablePublicAccess": "N"})
        self.assertEqual(config_call("GET", "/get", id=s3)["data"]["config"], {
            "@class": S3_CLASS, "endpoint": "", "domain": None, "bucket": "", "accessKey": "", "accessSecret": "",
            "enablePathStyleAccess": True, "enablePublicAccess": False, "region": None})

    def test_update_parses_with_stored_storage(self):
        # Java：parseClientConfig(config.getStorage(), ...) 用库里的 storage，updateById 写入请求的 storage
        config_id = create_config("e2e-php 改存储器 " + tag(), 1, {"domain": "http://a.example"}, remark="r")
        self.assertEqual(config_call("PUT", "/update", {"id": config_id, "name": "改", "storage": 10,
                                                        "config": {"domain": "http://b.example"}}), ok(True))
        got = config_call("GET", "/get", id=config_id)["data"]
        self.assertEqual((got["name"], got["storage"], got["remark"], got["config"]),
                         ("改", 10, "r", {"@class": DB_CLASS, "domain": "http://b.example"}))
        # 第一次修改已把库里的 storage 写成 10：再修改按 LOCAL 配置类校验，缺 basePath 报错（与请求的 storage 无关）
        self.assertEqual(config_call("PUT", "/update", {"id": config_id, "name": "改", "storage": 1,
                                                        "config": {"domain": "http://b.example"}}),
                         error(400, "请求参数不正确:基础路径不能为空"))
        self.assertEqual(stored(config_id)[0], "10")
        # 不带 id：selectById(null) 查不到，报不存在
        self.assertEqual(config_call("PUT", "/update", {"name": "x", "storage": 1, "config": {"domain": "http://a"}}),
                         CONFIG_NOT_EXISTS)

    def test_stored_config_parsing(self):
        name = "e2e-php 库里配置 " + tag()
        # 老包路径按类名兼容；缺的字段为 null；字段照 hutool 转换（"true" → true，1 → true，"21" 这类在整数字段转数字）
        legacy = insert_raw(name + " 老包", 20, '{"@class":"old.pkg.S3FileClientConfig","endpoint":"e","bucket":"b",'
                                              '"accessKey":"k","accessSecret":"s","enablePathStyleAccess":"true",'
                                              '"enablePublicAccess":1}')
        self.assertEqual(list(config_call("GET", "/get", id=legacy)["data"]["config"].items()), [
            ("@class", S3_CLASS), ("endpoint", "e"), ("domain", None), ("bucket", "b"), ("accessKey", "k"),
            ("accessSecret", "s"), ("enablePathStyleAccess", True), ("enablePublicAccess", True), ("region", None)])
        # 解析不了的 config：读到该行的 get、page、删除都按系统异常，不删除任何行
        broken = insert_raw(name + " 坏", 1, "not json")
        unknown = insert_raw(name + " 未知类", 1, '{"@class":"DBFileClientConfig","domain":"d"}')
        other = create_config(name + " 好", 1, {"domain": "http://a.example"})
        try:
            for bad in (broken, unknown):
                with self.subTest(bad=bad):
                    self.assertEqual(config_call("GET", "/get", id=bad), SYSTEM_ERROR)
                    self.assertEqual(config_call("PUT", "/update", {"id": bad, "name": "x", "storage": 1,
                                                                    "config": {"domain": "http://a"}}), SYSTEM_ERROR)
                    self.assertEqual(config_call("DELETE", "/delete", id=bad), SYSTEM_ERROR)
                    self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{other},{bad}"), SYSTEM_ERROR)
            self.assertEqual(config_call("GET", "/page", pageNo=1, pageSize=10, name=name), SYSTEM_ERROR)
            self.assertEqual([stored(i)[2] for i in (broken, unknown, other)], ["0", "0", "0"])
            # 不读坏行的查询不受影响
            page = config_call("GET", "/page", pageNo=1, pageSize=10, name=name + " 好")["data"]
            self.assertEqual([item["id"] for item in page["list"]], [other])
        finally:
            run_sql(f"UPDATE infra_file_config SET deleted = b'1' WHERE id IN ({broken}, {unknown});")
        self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{other},{legacy}"), ok(True))
        self.assertEqual([stored(i)[2] for i in (other, legacy)], ["1", "1"])

    def test_blank_stored_config_reads_as_null(self):
        # MyBatis-Plus 3.5.18.1 AbstractJsonTypeHandler：StringUtils.isBlank(json) ? null : parse(json)。空白的历史配置读成
        # null，详情、分页照常返回；修改按库里的 storage 写回正常配置；单删、批删照常
        name = "e2e-php 空白配置 " + tag()
        blank = [insert_raw(name + f" {i}", 1, text) for i, text in enumerate(("", " ", "\t\n", "\u3000\u2003"))]
        try:
            for config_id in blank:
                got = config_call("GET", "/get", id=config_id)["data"]
                self.assertEqual((got["id"], got["config"]), (config_id, None))
            page = config_call("GET", "/page", pageNo=1, pageSize=10, name=name)["data"]
            self.assertEqual(([item["id"] for item in page["list"]], {item["config"] for item in page["list"]}),
                             (blank[::-1], {None}))
            self.assertEqual(config_call("PUT", "/update", {"id": blank[0], "name": name + " 改", "storage": 1,
                                                            "config": {"domain": "http://a.example"}}), ok(True))
            self.assertEqual(config_call("GET", "/get", id=blank[0])["data"]["config"],
                             {"@class": DB_CLASS, "domain": "http://a.example"})
            self.assertEqual(config_call("DELETE", "/delete", id=blank[1]), ok(True))
            self.assertEqual(config_call("DELETE", "/delete-list", ids=f"{blank[2]},{blank[3]}"), ok(True))
            self.assertEqual([stored(i)[2] for i in blank], ["0", "1", "1", "1"])
            # 不换行空格不是 Character.isWhitespace：按非空白解析，失败为系统异常
            nbsp = insert_raw(name + " nbsp", 1, "\u00a0")
            self.assertEqual(config_call("GET", "/get", id=nbsp), SYSTEM_ERROR)
        finally:
            run_sql(f"UPDATE infra_file_config SET deleted = b'1' WHERE name LIKE {sql_string(name + '%')};")

    def test_delete_list_members(self):
        # 只有 null 成员（`ids=,`）时 IN (null) 匹配不到行，成功；没有成员（`ids=`）时 MyBatis 拼出 IN ()，系统异常
        self.assertEqual(config_call("DELETE", "/delete-list", ids=","), ok(True))
        self.assertEqual(config_call("DELETE", "/delete-list", ids=""), SYSTEM_ERROR)
        self.assertEqual(config_call("DELETE", "/delete-list")["code"], 400)

    def test_page_filters(self):
        name = "e2e-php 分页 " + tag()
        db = create_config(name + " db", 1, {"domain": "http://a.example"})
        local = create_config(name + " local", 10, {"basePath": "/tmp", "domain": "http://a.example"})
        page = config_call("GET", "/page", pageNo=1, pageSize=10, name=name)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (2, [local, db]))
        self.assertEqual(list(page["list"][0]), ["id", "name", "storage", "master", "config", "remark", "createTime"])
        self.assertEqual([item["id"] for item in config_call("GET", "/page", pageNo=1, pageSize=10, name=name,
                                                             storage=10)["data"]["list"]], [local])
        self.assertEqual(config_call("GET", "/page", pageNo=1, pageSize=10, name=name,
                                     createTime=["2000-01-01 00:00:00", "2000-01-02 00:00:00"])["data"],
                         {"list": [], "total": 0})
        self.assertEqual(config_call("GET", "/page", pageNo=1, pageSize=10, storage="x")["code"], 400)


if __name__ == "__main__":
    unittest.main()
