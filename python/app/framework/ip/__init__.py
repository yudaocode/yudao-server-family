"""地区与 IP 归属地（Java yudao-spring-boot-starter-biz-ip 的 AreaUtils、IPUtils，规则同 Go 参照 `framework/ip`）。

地区树在 area，IP 查地区编号在 search；数据文件与来源见同目录 NOTICE。
"""

from app.framework.ip.area import ID_CHINA, ID_GLOBAL, Area, format_area, get_area
from app.framework.ip.search import IpLookupError, check_ip, get_area_id, search

__all__ = [
    "ID_CHINA",
    "ID_GLOBAL",
    "Area",
    "IpLookupError",
    "check_ip",
    "format_area",
    "get_area",
    "get_area_id",
    "search",
]
