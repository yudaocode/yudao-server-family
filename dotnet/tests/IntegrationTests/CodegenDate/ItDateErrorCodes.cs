using Yudao.Framework.Common.Exceptions;

namespace Yudao.Module.Infra.Itdate;

/// <summary>
/// 日期查询演示的错误码。TODO 待办：请把下面的错误码移到本模块的 ErrorCodeConstants（对应 Java ErrorCodeConstants），并给「TODO 补充编号」设置错误码编号！！！
/// </summary>
internal static class ItDateErrorCodes
{
    // ========== 日期查询演示 TODO 补充编号 ==========
    public static readonly ErrorCode ItDateNotExists = new(1_000_000_000 /* TODO 补充编号 */, "日期查询演示不存在");
}
