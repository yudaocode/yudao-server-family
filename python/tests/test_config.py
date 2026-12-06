import pytest

from app.config import ConfigError, load_config
from app.framework.captcha.engine import CaptchaType

BASE = {"YUDAO_DATABASE_URL": "mysql://u:secret@127.0.0.1:3306/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:6379/0"}


def test_defaults_and_overrides() -> None:
    config = load_config(BASE)
    assert (config.host, config.port, config.time_zone.key) == ("127.0.0.1", 48080, "Asia/Shanghai")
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


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"YUDAO_DATABASE_URL": ""}, "缺少环境变量 YUDAO_DATABASE_URL"),
        ({"YUDAO_SERVER_ADDR": "nope"}, "YUDAO_SERVER_ADDR"),
        ({"YUDAO_CAPTCHA_TYPE": "both"}, "YUDAO_CAPTCHA_TYPE"),
        ({"YUDAO_CAPTCHA_ENABLE": "maybe"}, "YUDAO_CAPTCHA_ENABLE"),
        ({"YUDAO_DATABASE_MAX_OPEN_CONNS": "0"}, "YUDAO_DATABASE_MAX_OPEN_CONNS"),
        ({"YUDAO_DATABASE_URL": "postgres://u:secret@h/db"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "mysql://u:secret@h:99999/db"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_DATABASE_URL": "mysql://u:secret@h:3306/"}, "YUDAO_DATABASE_URL"),
        ({"YUDAO_REDIS_URL": "http://:secret@h:6379/0"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@h:6379/abc"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@h:70000/0"}, "YUDAO_REDIS_URL"),
        ({"YUDAO_REDIS_URL": "redis://:secret@/0"}, "YUDAO_REDIS_URL"),
    ],
)
def test_invalid(override: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message) as raised:
        load_config({**BASE, **override})
    # 连接串错误只写固定格式说明，不回显密码
    assert "secret" not in str(raised.value)
