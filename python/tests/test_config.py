import pytest

from app.config import ConfigError, load_config
from app.framework.captcha.engine import CaptchaType

BASE = {"YUDAO_DATABASE_URL": "mysql://u:secret@127.0.0.1:3306/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:6379/0"}


def test_defaults_and_overrides() -> None:
    config = load_config(BASE)
    assert (config.host, config.port, config.time_zone.key) == ("127.0.0.1", 48080, "Asia/Shanghai")
    assert not config.job_cluster_enable
    assert load_config({**BASE, "YUDAO_JOB_CLUSTER_ENABLE": "true"}).job_cluster_enable
    assert config.captcha_enable and config.captcha_type is CaptchaType.BLOCK_PUZZLE
    assert "secret" not in repr(config)
    config = load_config(
        {
            **BASE,
            "YUDAO_SERVER_ADDR": "127.0.0.1:0",
            "YUDAO_CAPTCHA_ENABLE": "false",
            "YUDAO_CAPTCHA_TYPE": "pictureWord",
            "YUDAO_LOG_LEVEL": "WARN",
        }
    )
    assert config.port == 0 and not config.captcha_enable and config.captcha_type is CaptchaType.PICTURE_WORD
    # 验证码范围（同 Go）：默认 100000-999999，可改成 Java application.yaml 的 9999-9999
    assert (load_config(BASE).sms_code_begin, load_config(BASE).sms_code_end) == (100000, 999999)
    config = load_config({**BASE, "YUDAO_SMS_CODE_BEGIN": "9999", "YUDAO_SMS_CODE_END": "9999"})
    assert (config.sms_code_begin, config.sms_code_end) == (9999, 9999)
    # PostgreSQL 连接串（同 Go）：postgres:// 与 postgresql:// 都可以
    pg_url = "postgres://u:secret@127.0.0.1:5432/db?sslmode=disable"
    assert load_config({**BASE, "YUDAO_DATABASE_URL": pg_url}).database_url == pg_url


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"YUDAO_DATABASE_URL": ""}, "缺少环境变量 YUDAO_DATABASE_URL"),
        ({"YUDAO_SERVER_ADDR": "nope"}, "YUDAO_SERVER_ADDR"),
        ({"YUDAO_CAPTCHA_TYPE": "both"}, "YUDAO_CAPTCHA_TYPE"),
        ({"YUDAO_CAPTCHA_ENABLE": "maybe"}, "YUDAO_CAPTCHA_ENABLE"),
        ({"YUDAO_DATABASE_MAX_OPEN_CONNS": "0"}, "YUDAO_DATABASE_MAX_OPEN_CONNS"),
        ({"YUDAO_DATABASE_URL": "sqlite://u:secret@h/db"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "postgres://u:secret@h/db?sslmode=bogus"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "postgres://u:secret@h/db?connect_timeout=5"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "postgres://u:secret@h:0/db"}, "端口不能为 0"),
        ({"YUDAO_DATABASE_URL": "mysql://u:secret@h:99999/db"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "mysql://u:secret@h:3306/"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_REDIS_URL": "http://:secret@h:6379/0"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@h:6379/abc"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@h:70000/0"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@/0"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_SMS_CODE_BEGIN": "-1"}, "YUDAO_SMS_CODE_BEGIN 只能是非负整数"),
        ({"YUDAO_SMS_CODE_END": "1e3"}, "YUDAO_SMS_CODE_END 只能是非负整数"),
        ({"YUDAO_SMS_CODE_BEGIN": "5", "YUDAO_SMS_CODE_END": "4"}, "不能大于"),
        ({"YUDAO_SMS_CODE_BEGIN": "0", "YUDAO_SMS_CODE_END": "1000000"}, "不能超过 999999"),
    ],
)
def test_invalid(override: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message) as raised:
        load_config({**BASE, **override})
    # 连接串错误只写固定格式说明，不回显密码
    assert "secret" not in str(raised.value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", ""), ("http://127.0.0.1:8080", "http://127.0.0.1:8080"), ("http://127.0.0.1:0080/", "http://127.0.0.1:80")],
)
def test_social_api_base_override(value: str, expected: str) -> None:
    """测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE（同 Go）：只接受 http://127.0.0.1:端口。"""
    assert load_config({**BASE, "YUDAO_SOCIAL_API_BASE_OVERRIDE": value}).social_api_base_override == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8080",
        "http://localhost:8080",
        "http://10.0.0.1:8080",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://127.0.0.1:70000",
        "http://127.0.0.1:8080/api",
        "http://127.0.0.1:8080?x=1",
        "http://127.0.0.1:8080#f",
        "http://u:p@127.0.0.1:8080",
        "http://127.0.0.1:abc",
        "127.0.0.1:8080",
    ],
)
def test_social_api_base_override_invalid(value: str) -> None:
    with pytest.raises(ConfigError, match="YUDAO_SOCIAL_API_BASE_OVERRIDE 只能是"):
        load_config({**BASE, "YUDAO_SOCIAL_API_BASE_OVERRIDE": value})
