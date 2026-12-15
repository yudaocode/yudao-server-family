import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.apache.poi.ss.usermodel.Cell;
import org.apache.poi.ss.usermodel.CellStyle;
import org.apache.poi.ss.usermodel.DataFormatter;
import org.apache.poi.ss.usermodel.DateUtil;
import org.apache.poi.ss.usermodel.Font;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Sheet;
import org.apache.poi.ss.usermodel.Workbook;
import org.apache.poi.ss.usermodel.WorkbookFactory;
import org.apache.poi.xssf.usermodel.XSSFCellStyle;
import org.apache.poi.xssf.usermodel.XSSFColor;

/**
 * POI 5.5.1 逐格检查工作簿，输出与共享样例 login-log.cells.json 相同的结构（工作表、行、每格的类型、值、日期标记、
 * 格式串、字体、填充、对齐与边框，列宽按 1/256 字符取整）。用法：java PoiInspect 输入.xlsx 输出.json。
 *
 * @author 芋道源码
 */
public class PoiInspect {

    public static void main(String[] args) throws Exception {
        Map<String, Object> result = new LinkedHashMap<>();
        DataFormatter formatter = new DataFormatter();
        try (InputStream in = Files.newInputStream(Path.of(args[0])); Workbook workbook = WorkbookFactory.create(in)) {
            List<Object> sheets = new ArrayList<>();
            for (int s = 0; s < workbook.getNumberOfSheets(); s++) {
                Sheet sheet = workbook.getSheetAt(s);
                Map<String, Object> info = new LinkedHashMap<>();
                info.put("name", sheet.getSheetName());
                info.put("hidden", workbook.isSheetHidden(s) || workbook.isSheetVeryHidden(s));
                info.put("dataValidations", sheet.getDataValidations().size());
                info.put("mergedRegions", sheet.getNumMergedRegions());
                List<Object> rows = new ArrayList<>();
                int maxCol = 0;
                for (Row row : sheet) {
                    List<Object> cells = new ArrayList<>();
                    for (Cell cell : row) {
                        maxCol = Math.max(maxCol, cell.getColumnIndex() + 1);
                        Map<String, Object> c = new LinkedHashMap<>();
                        c.put("ref", cell.getAddress().formatAsString());
                        c.put("type", cell.getCellType().name());
                        switch (cell.getCellType()) {
                            case STRING -> c.put("value", cell.getStringCellValue());
                            case NUMERIC -> {
                                c.put("value", cell.getNumericCellValue());
                                if (DateUtil.isCellDateFormatted(cell)) {
                                    c.put("date", true);
                                }
                            }
                            case BOOLEAN -> c.put("value", cell.getBooleanCellValue());
                            default -> c.put("value", formatter.formatCellValue(cell));
                        }
                        CellStyle style = cell.getCellStyle();
                        c.put("format", style.getDataFormatString());
                        Font font = workbook.getFontAt(style.getFontIndex());
                        c.put("font", font.getFontName() + "/" + font.getFontHeightInPoints() + (font.getBold() ? "/bold" : ""));
                        c.put("fill", style.getFillPattern().name() + "/" + color(style));
                        c.put("align", style.getAlignment().name() + "/" + style.getVerticalAlignment().name()
                                + (style.getWrapText() ? "/wrap" : ""));
                        c.put("border", style.getBorderTop().name() + "," + style.getBorderBottom().name() + ","
                                + style.getBorderLeft().name() + "," + style.getBorderRight().name());
                        cells.add(c);
                    }
                    Map<String, Object> r = new LinkedHashMap<>();
                    r.put("row", row.getRowNum() + 1);
                    r.put("height", row.getHeightInPoints());
                    r.put("cells", cells);
                    rows.add(r);
                }
                List<Integer> widths = new ArrayList<>();
                for (int c = 0; c < maxCol; c++) {
                    widths.add(sheet.getColumnWidth(c) / 256);
                }
                info.put("columnWidths", widths);
                info.put("rows", rows);
                sheets.add(info);
            }
            result.put("sheets", sheets);
        }
        Files.writeString(Path.of(args[1]), toJson(result) + "\n", StandardCharsets.UTF_8);
    }

    private static String color(CellStyle style) {
        if (style instanceof XSSFCellStyle xssf) {
            XSSFColor color = xssf.getFillForegroundXSSFColor();
            if (color == null) {
                return "none";
            }
            if (color.isIndexed()) {
                return "indexed:" + color.getIndexed();
            }
            return color.getARGBHex() == null ? "theme:" + color.getTheme() : "argb:" + color.getARGBHex();
        }
        return "index:" + style.getFillForegroundColor();
    }

    /** 只用到 Map、List、String、Number、Boolean，不引入 JSON 库；double 按 Double#toString（与 Jackson 相同）。 */
    private static String toJson(Object value) {
        if (value instanceof Map<?, ?> map) {
            List<String> parts = new ArrayList<>();
            map.forEach((k, v) -> parts.add(quote(k.toString()) + ":" + toJson(v)));
            return "{" + String.join(",", parts) + "}";
        }
        if (value instanceof List<?> list) {
            List<String> parts = new ArrayList<>();
            list.forEach(v -> parts.add(toJson(v)));
            return "[" + String.join(",", parts) + "]";
        }
        if (value instanceof String text) {
            return quote(text);
        }
        return String.valueOf(value);
    }

    private static String quote(String text) {
        StringBuilder sb = new StringBuilder("\"");
        for (char ch : text.toCharArray()) {
            switch (ch) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                default -> {
                    if (ch < 0x20) {
                        sb.append(String.format("\\u%04x", (int) ch));
                    } else {
                        sb.append(ch);
                    }
                }
            }
        }
        return sb.append('"').toString();
    }
}
