"""PHP 运行 e2e/tests 文件存储用例（test_infra_file_storage）时的地址换算（run.sh --file-storage）。

PHP 的 FPM 在本轮 Docker 网络里，外置存储（MinIO、SFTP、FTP）的配置要写网络里的「容器名:端口」，E2E_FILE_* 给的就是
这些地址，服务返回的 S3 地址也以这个主机名开头；用例进程在宿主机上，只能经映射到 127.0.0.1 的端口访问。加载用例模块后
替换它的 http() 与 FtpReader.__enter__：按 E2E_FILE_HOST_MAP（`容器名:端口=127.0.0.1:端口`，空格分隔）把连接改到映射
端口，Host 头保持原来的「容器名:端口」（SigV4 签名包含 Host）；`桶名.容器名:端口`（S3 虚拟主机风格）按容器名换算。
虚拟主机风格还要 FPM 能解析「桶名.容器名」：用例模块的 setUpModule 建好两个桶后，把 MinIO 以这两个名字为别名接入
E2E_FILE_S3_VHOST_NETWORK（run.sh 已把三个 FPM 接入该网络）。断言、请求方法与内容不变。
"""

import ftplib
import os
import urllib.parse

import e2e_support


def _mapping():
    return dict(pair.split("=", 1) for pair in os.environ.get("E2E_FILE_HOST_MAP", "").split())


def _target(mapping, netloc):
    if netloc in mapping:
        return mapping[netloc]
    for source, target in mapping.items():
        if netloc.endswith("." + source):
            return target
    return None


def install(modules):
    """test_infra_file_storage 已加载且提供了 E2E_FILE_HOST_MAP 时替换；找不到替换目标时报错（e2e/tests 改名后不悄悄失效）。"""
    module = modules.get("test_infra_file_storage")
    mapping = _mapping()
    if module is None or not mapping:
        return None
    original = getattr(module, "http", None)
    reader = getattr(module, "FtpReader", None)
    if not callable(original) or reader is None or not callable(getattr(reader, "__enter__", None)):
        raise RuntimeError("test_infra_file_storage.http 或 FtpReader 不存在（e2e/tests 可能改了名称）")

    def http(method, url, data=None, headers=None):
        parts = urllib.parse.urlsplit(url)
        target = _target(mapping, parts.netloc)
        if target is None:
            return original(method, url, data, headers)
        headers = dict(headers or {})
        headers.setdefault("Host", parts.netloc)
        return original(method, urllib.parse.urlunsplit(parts._replace(netloc=target)), data, headers)

    module.http = http
    ftp_target = mapping.get(f"{os.environ.get('E2E_FILE_FTP_HOST')}:{os.environ.get('E2E_FILE_FTP_PORT')}")
    if ftp_target:
        host, port = ftp_target.rsplit(":", 1)

        def enter(self):
            # 同 FtpReader.__enter__，只把地址换成映射端口；被动模式的数据连接由 ftplib 连控制连接的主机
            self.ftp = ftplib.FTP(encoding="utf-8")
            self.ftp.connect(host, int(port), timeout=15)
            self.ftp.login(os.environ["E2E_FILE_FTP_USER"], os.environ["E2E_FILE_FTP_PASSWORD"])
            self.ftp.set_pasv(True)
            return self

        reader.__enter__ = enter
    network, minio = os.environ.get("E2E_FILE_S3_VHOST_NETWORK"), os.environ.get("E2E_FILE_S3_CONTAINER")
    set_up, state = getattr(module, "setUpModule", None), getattr(module, "_STATE", None)
    if network and minio:
        if not callable(set_up) or not isinstance(state, dict):
            raise RuntimeError("test_infra_file_storage.setUpModule 或 _STATE 不存在（e2e/tests 可能改了名称）")

        def set_up_module():
            set_up()
            aliases = [arg for key in ("pub_bucket", "priv_bucket") for arg in ("--alias", f"{state[key]}.{minio}")]
            e2e_support._docker("network", "connect", *aliases, network, minio)

        module.setUpModule = set_up_module
    return "test_infra_file_storage.http、FtpReader.__enter__、setUpModule"
