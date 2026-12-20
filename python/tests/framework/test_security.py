"""令牌提取、请求头编号、AntPathMatcher 语义与 Java 字符串工具。"""

from app.framework.common.util.text import has_text, trim_control
from app.framework.security import obtain_authorization
from app.framework.tenant import TenantScope
from app.framework.web.security import ant_match, parse_long_header


def test_obtain_authorization() -> None:
    assert obtain_authorization("Bearer abc ", None) == "abc"
    assert obtain_authorization("xBearer abc", None) == "abc"
    assert obtain_authorization("bearer abc", None) == "bearer abc"
    assert obtain_authorization("", "Bearer t") == "t"
    assert obtain_authorization(None, "plain") == "plain"
    assert obtain_authorization(" ", None) is None
    assert obtain_authorization(None, None) is None


def test_parse_long_header() -> None:
    assert parse_long_header("123") == 123
    assert parse_long_header("-1") == -1
    assert parse_long_header(" 1") is None
    assert parse_long_header(chr(0xFF11)) is None
    assert parse_long_header("not-a-number") is None
    assert parse_long_header("9223372036854775808") is None
    assert parse_long_header(None) is None


def test_ant_match() -> None:
    assert ant_match("/admin-api/system/tenant/simple-list", "/admin-api/system/tenant/simple-list")
    assert ant_match("/admin-api/system/tenant/simple-list", "/admin-api//system/tenant/simple-list")
    assert not ant_match("/admin-api/system/tenant/simple-list", "/admin-api/system/tenant/simple-list/")
    assert ant_match("/admin-api/infra/file/{configId}/get", "/admin-api/infra/file/1/get")
    assert not ant_match("/admin-api/a", "/admin-api/a/b")
    # 结尾的 `**` 匹配零个或多个段（Infra SecurityConfiguration 的 `/admin-api/infra/file/*/get/**`）
    tail = "/admin-api/infra/file/{configId}/get/**"
    for path in (
        "/admin-api/infra/file/1/get",
        "/admin-api/infra/file/1/get/",
        "/admin-api/infra/file/1/get/a.png",
        "/admin-api/infra/file/1/get/a/b/c.png",
        "/admin-api/infra/file/x/get//a.png",
    ):
        assert ant_match(tail, path), path
    for path in ("/admin-api/infra/file/1", "/admin-api/infra/file/1/put/a.png", "/admin-api/infra/file/get/a.png"):
        assert not ant_match(tail, path), path


def test_java_strings_and_tenant_scope() -> None:
    assert trim_control("\u0000 a \t") == "a"
    assert trim_control(chr(0x3000) + "a" + chr(0x3000)) == chr(0x3000) + "a" + chr(0x3000)
    assert not has_text("\t \n")
    assert has_text(chr(0xA0))
    assert str(TenantScope.of(1)) == "tenant(1)"
    assert TenantScope.ignore("依据").is_ignore
