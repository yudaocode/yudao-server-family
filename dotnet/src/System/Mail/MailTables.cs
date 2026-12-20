namespace Yudao.Module.System.Mail;

/// <summary>
/// 邮箱账号、邮件模板与邮件日志用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class MailTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_mail_account", ["id", "mail", "username", "password", "host", "port", "ssl_enable", "starttls_enable", "timeout",
            "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_mail_template", ["id", "name", "code", "account_id", "nickname", "title", "content", "params", "status", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_mail_log", ["id", "user_id", "user_type", "to_mails", "cc_mails", "bcc_mails", "account_id", "from_mail", "template_id",
            "template_code", "template_nickname", "template_title", "template_content", "template_params", "send_status", "send_time",
            "send_message_id", "send_exception", "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
