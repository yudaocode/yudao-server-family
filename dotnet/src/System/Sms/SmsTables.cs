namespace Yudao.Module.System.Sms;

/// <summary>
/// 短信渠道、模板、日志与验证码用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class SmsTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_sms_channel", ["id", "signature", "code", "status", "remark", "api_key", "api_secret", "callback_url",
            "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_sms_template", ["id", "type", "status", "code", "name", "content", "params", "remark", "api_template_id", "channel_id",
            "channel_code", "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_sms_log", ["id", "channel_id", "channel_code", "template_id", "template_code", "template_type", "template_content",
            "template_params", "api_template_id", "mobile", "user_id", "user_type", "send_status", "send_time", "api_send_code", "api_send_msg",
            "api_request_id", "api_serial_no", "receive_status", "receive_time", "api_receive_code", "api_receive_msg",
            "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_sms_code", ["id", "mobile", "code", "create_ip", "scene", "today_index", "used", "used_time", "used_ip",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
