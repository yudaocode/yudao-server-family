"""system 模块共用的表映射（SQLAlchemy Core，只列本模块用到的列）。表结构以仓库根 sql/ 为准，应用不建表、不改表。

忽略租户的表（Java @TenantIgnore 实体，没有 tenant_id 列）：
- system_tenant：TenantDO 标注 @TenantIgnore，租户本身不属于任何租户；
- system_tenant_package：TenantPackageDO 标注 @TenantIgnore，套餐全局共享；
- system_menu：MenuDO 标注 @TenantIgnore，菜单全局共享，按角色菜单授权到租户；
- system_oauth2_client：OAuth2ClientDO 标注 @TenantIgnore，客户端全局共享；
- system_dict_type、system_dict_data：DictTypeDO、DictDataDO 标注 @TenantIgnore，字典全局共享（接口仍要求租户）；
- system_notify_template：NotifyTemplateDO 标注 @TenantIgnore，站内信模板全局共享（发送的站内信按租户隔离）；
- system_sms_channel、system_sms_template、system_sms_log：标注 @TenantIgnore，短信渠道、模板、日志全局共享；
- system_sms_code：SmsCodeDO 标注 @TenantIgnore，表里有 tenant_id 列，Java 不写（恒为 0）；这里与 Go 参照一样写入
  签发时的请求租户，使用时须一致（python/AGENTS.md 第 13 节）。
其余表带 tenant_id，查询、更新、删除都经 TenantScope 加条件。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Integer, MetaData, SmallInteger, String, Table, Text

from app.framework.db import Bit, Deleted, LocalDateTime, LongSet, NumericId

metadata = MetaData()

# 实体上的常量
DEPT_PARENT_ID_ROOT = 0  # DeptDO.PARENT_ID_ROOT
MENU_ID_ROOT = 0  # MenuDO.ID_ROOT
PACKAGE_ID_SYSTEM = 0  # TenantPackageDO.PACKAGE_ID_SYSTEM：系统租户的套餐编号


def _audit() -> list[Column[object]]:
    return [
        Column("creator", String(64)),
        Column("create_time", LocalDateTime()),
        Column("updater", String(64)),
        Column("update_time", LocalDateTime()),
        Column("deleted", Deleted()),
    ]


tenant = Table(
    "system_tenant",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("contact_user_id", BigInteger),
    Column("contact_name", String(30)),
    Column("contact_mobile", String(500)),
    Column("status", SmallInteger),
    Column("websites", String(1024)),
    Column("package_id", BigInteger),
    Column("expire_time", LocalDateTime()),
    Column("account_count", Integer),
    *_audit(),
)

users = Table(
    "system_users",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("username", String(30)),
    Column("password", String(100)),
    Column("nickname", String(30)),
    Column("remark", String(500)),
    Column("dept_id", BigInteger),
    Column("post_ids", String(255)),
    Column("email", String(50)),
    Column("mobile", String(11)),
    Column("sex", SmallInteger),
    Column("avatar", String(512)),
    Column("status", SmallInteger),
    Column("login_ip", String(50)),
    Column("login_date", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

oauth2_client = Table(
    "system_oauth2_client",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("client_id", String(255)),
    Column("secret", String(255)),
    Column("name", String(255)),
    Column("logo", String(255)),
    Column("description", String(255)),
    Column("status", SmallInteger),
    Column("access_token_validity_seconds", Integer),
    Column("refresh_token_validity_seconds", Integer),
    # 以下六个 List<String> 列按 JacksonTypeHandler 存成 JSON 数组
    Column("redirect_uris", String(255)),
    Column("authorized_grant_types", String(255)),
    Column("scopes", String(255)),
    Column("auto_approve_scopes", String(255)),
    Column("authorities", String(255)),
    Column("resource_ids", String(255)),
    Column("additional_information", String(4096)),
    *_audit(),
)

oauth2_access_token = Table(
    "system_oauth2_access_token",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("user_info", String(512)),
    Column("access_token", String(255)),
    Column("refresh_token", String(32)),
    Column("client_id", String(255)),
    Column("scopes", String(255)),
    Column("expires_time", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

oauth2_refresh_token = Table(
    "system_oauth2_refresh_token",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("refresh_token", String(32)),
    Column("user_type", SmallInteger),
    Column("client_id", String(255)),
    Column("scopes", String(255)),
    Column("expires_time", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

oauth2_code = Table(
    "system_oauth2_code",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

user_post = Table(
    "system_user_post",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("post_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

login_log = Table(
    "system_login_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("log_type", BigInteger),
    Column("trace_id", String(64)),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("username", String(50)),
    Column("result", SmallInteger),
    Column("user_ip", String(50)),
    Column("user_agent", String(512)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

user_role = Table(
    "system_user_role",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("role_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

role = Table(
    "system_role",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("code", String(100)),
    Column("sort", Integer),
    Column("data_scope", SmallInteger),
    Column("data_scope_dept_ids", LongSet(500)),
    Column("status", SmallInteger),
    Column("type", SmallInteger),
    Column("remark", String(500)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

tenant_package = Table(
    "system_tenant_package",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("status", SmallInteger),
    Column("remark", String(256)),
    Column("menu_ids", Text),
    *_audit(),
)

operate_log = Table(
    "system_operate_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("trace_id", String(64)),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("type", String(50)),
    Column("sub_type", String(50)),
    Column("biz_id", BigInteger),
    Column("action", String(2000)),
    Column("success", Bit()),
    Column("extra", String(2000)),
    Column("request_method", String(16)),
    Column("request_url", String(255)),
    Column("user_ip", String(50)),
    Column("user_agent", String(512)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

role_menu = Table(
    "system_role_menu",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("role_id", BigInteger),
    Column("menu_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

menu = Table(
    "system_menu",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(50)),
    Column("permission", String(100)),
    Column("type", SmallInteger),
    Column("sort", Integer),
    Column("parent_id", BigInteger),
    Column("path", String(200)),
    Column("icon", String(100)),
    Column("component", String(255)),
    Column("component_name", String(255)),
    Column("status", SmallInteger),
    Column("visible", Bit()),
    Column("keep_alive", Bit()),
    Column("always_show", Bit()),
    *_audit(),
)

dept = Table(
    "system_dept",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("parent_id", BigInteger),
    Column("sort", Integer),
    Column("leader_user_id", BigInteger),
    Column("phone", String(11)),
    Column("email", String(50)),
    Column("status", SmallInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

post = Table(
    "system_post",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("code", String(64)),
    Column("name", String(50)),
    Column("sort", Integer),
    Column("status", SmallInteger),
    Column("remark", String(500)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

dict_type = Table(
    "system_dict_type",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(100)),
    Column("type", String(100)),
    Column("status", SmallInteger),
    Column("remark", String(500)),
    *_audit(),
    Column("deleted_time", LocalDateTime()),
)

dict_data = Table(
    "system_dict_data",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("sort", Integer),
    Column("label", String(100)),
    Column("value", String(100)),
    Column("dict_type", String(100)),
    Column("status", SmallInteger),
    Column("color_type", String(100)),
    Column("css_class", String(100)),
    Column("remark", String(500)),
    *_audit(),
)

notice = Table(
    "system_notice",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("title", String(50)),
    Column("content", Text),
    Column("type", SmallInteger),
    Column("status", SmallInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

notify_template = Table(
    "system_notify_template",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(63)),
    Column("code", String(64)),
    Column("nickname", String(255)),
    Column("content", String(1024)),
    Column("type", SmallInteger),
    Column("params", String(255)),
    Column("status", SmallInteger),
    Column("remark", String(255)),
    *_audit(),
)

notify_message = Table(
    "system_notify_message",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("template_id", BigInteger),
    Column("template_code", String(64)),
    Column("template_nickname", String(63)),
    Column("template_content", String(1024)),
    Column("template_type", Integer),
    Column("template_params", String(255)),
    Column("read_status", Bit()),
    Column("read_time", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

social_client = Table(
    "system_social_client",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(255)),
    Column("social_type", SmallInteger),
    Column("user_type", SmallInteger),
    Column("client_id", String(255)),
    Column("client_secret", String(255)),
    Column("agent_id", String(255)),
    Column("public_key", String(2048)),
    Column("status", SmallInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

social_user = Table(
    "system_social_user",
    metadata,
    Column("id", NumericId, primary_key=True),
    Column("type", SmallInteger),
    Column("openid", String(32)),
    Column("token", String(256)),
    Column("raw_token_info", String(1024)),
    Column("nickname", String(32)),
    Column("avatar", String(255)),
    Column("raw_user_info", String(1024)),
    Column("code", String(256)),
    Column("state", String(256)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

social_user_bind = Table(
    "system_social_user_bind",
    metadata,
    Column("id", NumericId, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("social_type", SmallInteger),
    Column("social_user_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

mail_account = Table(
    "system_mail_account",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("mail", String(255)),
    Column("username", String(255)),
    Column("password", String(255)),
    Column("host", String(255)),
    Column("port", Integer),
    Column("ssl_enable", Bit()),
    Column("starttls_enable", Bit()),
    Column("timeout", Integer),
    *_audit(),
)

mail_template = Table(
    "system_mail_template",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(63)),
    Column("code", String(63)),
    Column("account_id", BigInteger),
    Column("nickname", String(255)),
    Column("title", String(255)),
    Column("content", String(10240)),
    Column("params", String(255)),
    Column("status", SmallInteger),
    Column("remark", String(255)),
    *_audit(),
)

mail_log = Table(
    "system_mail_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("to_mails", String(1024)),
    Column("cc_mails", String(1024)),
    Column("bcc_mails", String(1024)),
    Column("account_id", BigInteger),
    Column("from_mail", String(255)),
    Column("template_id", BigInteger),
    Column("template_code", String(63)),
    Column("template_nickname", String(255)),
    Column("template_title", String(255)),
    Column("template_content", Text),
    Column("template_params", String(255)),
    Column("send_status", SmallInteger),
    Column("send_time", LocalDateTime()),
    Column("send_message_id", String(255)),
    Column("send_exception", String(4096)),
    *_audit(),
)

sms_channel = Table(
    "system_sms_channel",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("signature", String(12)),
    Column("code", String(63)),
    Column("status", SmallInteger),
    Column("remark", String(255)),
    Column("api_key", String(128)),
    Column("api_secret", String(128)),
    Column("callback_url", String(255)),
    *_audit(),
)

sms_template = Table(
    "system_sms_template",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("type", SmallInteger),
    Column("status", SmallInteger),
    Column("code", String(63)),
    Column("name", String(63)),
    Column("content", String(255)),
    Column("params", String(255)),
    Column("remark", String(255)),
    Column("api_template_id", String(63)),
    Column("channel_id", BigInteger),
    Column("channel_code", String(63)),
    *_audit(),
)

sms_log = Table(
    "system_sms_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("channel_id", BigInteger),
    Column("channel_code", String(63)),
    Column("template_id", BigInteger),
    Column("template_code", String(63)),
    Column("template_type", SmallInteger),
    Column("template_content", Text),
    Column("template_params", Text),
    Column("api_template_id", String(63)),
    Column("mobile", String(11)),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("send_status", SmallInteger),
    Column("send_time", LocalDateTime()),
    Column("api_send_code", String(63)),
    Column("api_send_msg", String(255)),
    Column("api_request_id", String(255)),
    Column("api_serial_no", String(255)),
    Column("receive_status", SmallInteger),
    Column("receive_time", LocalDateTime()),
    Column("api_receive_code", String(63)),
    Column("api_receive_msg", String(255)),
    *_audit(),
)

sms_code = Table(
    "system_sms_code",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("mobile", String(11)),
    Column("code", String(6)),
    Column("create_ip", String(15)),
    Column("scene", SmallInteger),
    Column("today_index", SmallInteger),
    Column("used", SmallInteger),
    Column("used_time", LocalDateTime()),
    Column("used_ip", String(255)),
    Column("tenant_id", BigInteger),
    *_audit(),
)

ALL_TABLES = (
    tenant,
    users,
    oauth2_client,
    oauth2_access_token,
    oauth2_refresh_token,
    oauth2_code,
    user_post,
    login_log,
    user_role,
    role,
    tenant_package,
    operate_log,
    role_menu,
    menu,
    dept,
    post,
    dict_type,
    dict_data,
    notice,
    notify_template,
    notify_message,
    social_client,
    social_user,
    social_user_bind,
    mail_account,
    mail_template,
    mail_log,
    sms_channel,
    sms_template,
    sms_log,
    sms_code,
)


def required_columns() -> dict[str, list[str]]:
    """启动时只读检查的表与列。"""
    return {table.name: [column.name for column in table.columns] for table in ALL_TABLES}
