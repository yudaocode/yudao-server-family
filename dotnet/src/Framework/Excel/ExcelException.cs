namespace Yudao.Framework.Excel;

/// <summary>
/// Excel 导出、导入失败：生成时文本超长，读取时不是合法的 xlsx、zip 超限、XML 不良构、单元格无法转换。Java 里这些都是系统异常
/// （POI、Fesod 抛出的运行时异常），响应 code 500，所以这里是 <see cref="InvalidOperationException"/> 的子类，由异常中间件兜底。
/// </summary>
public sealed class ExcelException : InvalidOperationException
{
    public ExcelException(string message) : base(message)
    {
    }

    public ExcelException(string message, Exception innerException) : base(message, innerException)
    {
    }
}
