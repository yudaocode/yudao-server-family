import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import cn.iocoder.yudao.framework.common.biz.system.dict.DictDataCommonApi;
import cn.iocoder.yudao.framework.common.biz.system.dict.dto.DictDataRespDTO;
import cn.iocoder.yudao.framework.dict.core.DictFrameworkUtils;
import cn.iocoder.yudao.framework.excel.core.handler.ColumnWidthMatchStyleStrategy;
import cn.iocoder.yudao.framework.excel.core.handler.SelectSheetWriteHandler;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.system.controller.admin.logger.vo.loginlog.LoginLogRespVO;
import cn.iocoder.yudao.module.system.controller.admin.user.vo.user.UserImportExcelVO;
import cn.iocoder.yudao.module.system.controller.admin.user.vo.user.UserRespVO;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.databind.module.SimpleModule;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import jakarta.servlet.ServletOutputStream;
import jakarta.servlet.WriteListener;
import jakarta.servlet.http.HttpServletResponse;
import org.apache.fesod.sheet.FesodSheet;
import org.apache.fesod.sheet.converters.Converter;
import org.apache.fesod.sheet.converters.longconverter.LongStringConverter;
import org.apache.fesod.sheet.enums.CellDataTypeEnum;
import org.apache.fesod.sheet.exception.ExcelDataConvertException;
import org.apache.fesod.sheet.support.ExcelTypeEnum;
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
import org.springframework.web.multipart.MultipartFile;

/**
 * Java 基线（yudao-boot-mini-jdk17 @9be291b8 的 Fesod 2.1.0 + POI 5.5.1，取自其构建产物）的 Excel 对照：
 * read：经真实的 ExcelUtils.read(MultipartFile, UserImportExcelVO.class) 读取，字典替身返回初始化 SQL 的男女、开启关闭；
 * Long 按十进制文本写进 JSON（不经 JSON 数字，避免对照端解析时丢精度），转换失败时带 Fesod 的行、列下标；
 * write-template / write-export / write-dates：调用真实的 ExcelUtils.write(HttpServletResponse, ...)，参数同
 * UserController 的导入模板与导出，响应体写到文件、响应头写到 JSON；
 * write-login-log：同 LoginLogController#exportLoginLog 的 ExcelUtils.write(response, "登录日志.xls", "数据列表",
 * LoginLogRespVO.class, …)，一行与共享样例 login-log.xlsx 相同（字典替身给登录类型、登录结果各一项种子标签）；
 * write-xls：同一模板用 Fesod 写成 Excel 97-2003（BIFF），代表用户在 Excel 里另存为 .xls 的文件；
 * inspect：用 POI 列出工作表、单元格类型与值、样式、列宽，供与 ExcelJS 写出的文件逐格比较。输出 JSON。
 *
 * @author 芋道源码
 */
public class JavaExcel {

    /** 与 ExcelUtils.LONG_STRING_CONVERTER 相同（该字段为私有），只用于 write-xls。 */
    private static final Converter<Long> LONG_STRING_CONVERTER = new LongStringConverter() {
        @Override
        public CellDataTypeEnum supportExcelTypeKey() {
            return null;
        }
    };

    private static final ObjectMapper MAPPER = new ObjectMapper()
            .findAndRegisterModules()
            .registerModule(new SimpleModule()
                    .addSerializer(Long.class, ToStringSerializer.instance)
                    .addSerializer(Long.TYPE, ToStringSerializer.instance))
            .enable(SerializationFeature.INDENT_OUTPUT);

    public static void main(String[] args) throws Exception {
        DictFrameworkUtils.init(new DictStub());
        switch (args[0]) {
            case "read" -> {
                Map<String, Object> out = new LinkedHashMap<>();
                for (int i = 2; i < args.length; i++) {
                    out.put(new File(args[i]).getName(), read(Path.of(args[i])));
                }
                Files.writeString(Path.of(args[1]), MAPPER.writeValueAsString(out));
            }
            // UserController#importTemplate
            case "write-template" -> writeResponse(Path.of(args[1]), Path.of(args[2]), "用户导入模板.xls", "用户列表",
                    UserImportExcelVO.class, templateRows());
            // UserController#exportUserList 的写入调用
            case "write-export" -> writeResponse(Path.of(args[1]), Path.of(args[2]), "用户数据.xls", "数据",
                    UserRespVO.class, exportRows());
            case "write-dates" -> writeResponse(Path.of(args[1]), Path.of(args[2]), "用户数据.xls", "数据",
                    UserRespVO.class, dateRows());
            // LoginLogController#exportLoginLog 的写入调用
            case "write-login-log" -> writeResponse(Path.of(args[1]), Path.of(args[2]), "登录日志.xls", "数据列表",
                    LoginLogRespVO.class, loginLogRows());
            // 真正的 Excel 97-2003（BIFF）文件：Java 导入同样接受
            case "write-xls" -> write(Path.of(args[1]), "用户列表", UserImportExcelVO.class, templateRows(), ExcelTypeEnum.XLS);
            case "inspect" -> {
                Map<String, Object> out = new LinkedHashMap<>();
                for (int i = 2; i < args.length; i++) {
                    out.put(new File(args[i]).getName(), inspect(Path.of(args[i])));
                }
                Files.writeString(Path.of(args[1]), MAPPER.writeValueAsString(out));
            }
            default -> throw new IllegalArgumentException(args[0]);
        }
    }

    private static Object read(Path path) {
        Map<String, Object> result = new LinkedHashMap<>();
        try {
            byte[] bytes = Files.readAllBytes(path);
            List<UserImportExcelVO> rows = ExcelUtils.read(new BytesMultipartFile(bytes, path.getFileName().toString()), UserImportExcelVO.class);
            result.put("rows", rows);
        } catch (Throwable e) {
            Throwable root = e;
            for (Throwable t = e; t != null; t = t.getCause() == t ? null : t.getCause()) {
                root = t;
                if (t instanceof ExcelDataConvertException convert) {
                    // 0 起的行、列下标（行含表头），对照 ExcelJS 读取器报错的位置
                    result.put("rowIndex", convert.getRowIndex());
                    result.put("columnIndex", convert.getColumnIndex());
                }
            }
            result.put("error", e.getClass().getName());
            result.put("message", String.valueOf(e.getMessage()).lines().findFirst().orElse(""));
            result.put("root", root.getClass().getName() + ": " + String.valueOf(root.getMessage()).lines().findFirst().orElse(""));
        }
        return result;
    }

    /** 真实的 ExcelUtils.write：响应体写到 file，Content-Disposition 与 Content-Type 写到 headersFile。 */
    private static <T> void writeResponse(Path file, Path headersFile, String filename, String sheet, Class<T> head,
                                          List<T> data) throws Exception {
        CapturedResponse response = new CapturedResponse();
        ExcelUtils.write(response.proxy(), filename, sheet, head, data);
        Files.write(file, response.body.toByteArray());
        Map<String, Object> headers = new LinkedHashMap<>(response.headers);
        headers.put("contentType", response.contentType);
        Files.writeString(headersFile, MAPPER.writeValueAsString(headers));
    }

    /**
     * 日期契约样例：1900 年前后与闰日、1970、DST 曾经调整过的上海墙上时间、2038、9999 年，另加 200 个 1900-03-01 至 2100-01-01
     * 之间按固定步长取的秒级时刻（数据库 datetime 为秒精度，不含毫秒）。与 exceljs-user.mjs 的 DATE_ROWS 相同。
     */
    private static List<UserRespVO> dateRows() {
        List<LocalDateTime> dates = new ArrayList<>(List.of(
                LocalDateTime.of(1000, 1, 1, 0, 0, 0), LocalDateTime.of(1899, 12, 30, 12, 0, 0),
                LocalDateTime.of(1899, 12, 31, 23, 59, 59), LocalDateTime.of(1900, 1, 1, 0, 0, 0),
                LocalDateTime.of(1900, 2, 28, 23, 59, 59), LocalDateTime.of(1900, 3, 1, 0, 0, 0),
                LocalDateTime.of(1904, 1, 1, 0, 0, 0), LocalDateTime.of(1970, 1, 1, 0, 0, 0),
                LocalDateTime.of(1988, 4, 10, 2, 30, 0), LocalDateTime.of(2000, 2, 29, 12, 30, 45),
                LocalDateTime.of(2026, 12, 14, 23, 59, 58), LocalDateTime.of(2038, 1, 19, 3, 14, 8),
                LocalDateTime.of(9999, 12, 31, 23, 59, 59)));
        long base = LocalDateTime.of(1900, 3, 1, 0, 0).toEpochSecond(ZoneOffset.UTC);
        long range = LocalDateTime.of(2100, 1, 1, 0, 0).toEpochSecond(ZoneOffset.UTC) - base;
        for (long i = 1; i <= 200; i++) {
            dates.add(LocalDateTime.ofEpochSecond(base + (i * 2654435761L) % range, 0, ZoneOffset.UTC));
        }
        List<UserRespVO> rows = new ArrayList<>();
        for (int i = 0; i < dates.size(); i++) {
            UserRespVO row = new UserRespVO();
            row.setId(i + 1L);
            row.setUsername("d" + (i + 1));
            row.setSex(1);
            row.setStatus(0);
            row.setLoginDate(dates.get(i));
            rows.add(row);
        }
        return rows;
    }

    private static List<UserImportExcelVO> templateRows() {
        return Arrays.asList(
                UserImportExcelVO.builder().username("yunai").deptId(1L).email("yunai@iocoder.cn").mobile("15601691300")
                        .nickname("芋道").status(0).sex(1).build(),
                UserImportExcelVO.builder().username("yuanma").deptId(2L).email("yuanma@iocoder.cn").mobile("15601701300")
                        .nickname("源码").status(1).sex(2).build());
    }

    private static <T> void write(Path path, String sheet, Class<T> head, List<T> data, ExcelTypeEnum type) throws Exception {
        try (OutputStream out = new FileOutputStream(path.toFile())) {
            FesodSheet.write(out, head)
                    .excelType(type)
                    .autoCloseStream(false)
                    .registerWriteHandler(new ColumnWidthMatchStyleStrategy())
                    .registerWriteHandler(new SelectSheetWriteHandler(head))
                    .registerConverter(LONG_STRING_CONVERTER)
                    .sheet(sheet).doWrite(data);
        }
    }

    /** 登录日志导出的一行：超出 JS 安全整数的编号、两项字典、闰日时间（与 exceljs-user.mjs 的 LOGIN_LOG_ROWS 相同）。 */
    private static List<LoginLogRespVO> loginLogRows() {
        LoginLogRespVO row = new LoginLogRespVO();
        row.setId(9007199254740993L);
        row.setLogType(100);
        row.setUsername("excel-test");
        row.setResult(10);
        row.setUserIp("127.0.0.1");
        row.setUserAgent("Family Excel Test");
        row.setCreateTime(LocalDateTime.of(2024, 2, 29, 12, 34, 56));
        return List.of(row);
    }

    /** 导出样例：Long 编号含超出 JS 安全整数的值，空值、字典值找不到、日期时间。 */
    private static List<UserRespVO> exportRows() {
        List<UserRespVO> rows = new ArrayList<>();
        UserRespVO a = new UserRespVO();
        a.setId(1L);
        a.setUsername("admin");
        a.setNickname("芋道源码");
        a.setDeptName("研发部门");
        a.setEmail("aoteman@126.com");
        a.setMobile("18818260277");
        a.setSex(1);
        a.setStatus(0);
        a.setLoginIp("127.0.0.1");
        a.setLoginDate(LocalDateTime.of(2026, 12, 14, 23, 59, 58));
        rows.add(a);
        UserRespVO b = new UserRespVO();
        b.setId(9007199254740993L);
        b.setUsername("big");
        b.setNickname("大编号");
        b.setSex(9);
        b.setStatus(1);
        rows.add(b);
        return rows;
    }

    private static Object inspect(Path path) throws Exception {
        Map<String, Object> result = new LinkedHashMap<>();
        DataFormatter formatter = new DataFormatter();
        try (InputStream in = Files.newInputStream(path); Workbook workbook = WorkbookFactory.create(in)) {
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
                        c.put("align", style.getAlignment().name() + "/" + style.getVerticalAlignment().name() + (style.getWrapText() ? "/wrap" : ""));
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
        return result;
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

    /** 初始化 SQL 的 system_user_sex（男 1、女 2）、common_status（开启 0、关闭 1），登录类型「账号登录」100、登录结果「账号或密码不正确」10。 */
    private static final class DictStub implements DictDataCommonApi {
        @Override
        public List<DictDataRespDTO> getDictDataList(String dictType) {
            List<DictDataRespDTO> list = new ArrayList<>();
            if ("system_user_sex".equals(dictType)) {
                list.add(dict(dictType, "男", "1"));
                list.add(dict(dictType, "女", "2"));
            } else if ("common_status".equals(dictType)) {
                list.add(dict(dictType, "开启", "0"));
                list.add(dict(dictType, "关闭", "1"));
            } else if ("system_login_type".equals(dictType)) {
                list.add(dict(dictType, "账号登录", "100"));
            } else if ("system_login_result".equals(dictType)) {
                list.add(dict(dictType, "账号或密码不正确", "10"));
            }
            return list;
        }

        private static DictDataRespDTO dict(String type, String label, String value) {
            DictDataRespDTO dto = new DictDataRespDTO();
            dto.setDictType(type);
            dto.setLabel(label);
            dto.setValue(value);
            dto.setStatus(0);
            return dto;
        }
    }

    /** 只实现 ExcelUtils.write 用到的 HttpServletResponse 方法（输出流、加响应头、内容类型），调到其它方法即失败。 */
    private static final class CapturedResponse implements InvocationHandler {

        private final ByteArrayOutputStream body = new ByteArrayOutputStream();
        private final Map<String, String> headers = new LinkedHashMap<>();
        private String contentType;

        private final ServletOutputStream stream = new ServletOutputStream() {
            @Override
            public boolean isReady() {
                return true;
            }

            @Override
            public void setWriteListener(WriteListener listener) {
            }

            @Override
            public void write(int b) {
                body.write(b);
            }

            @Override
            public void write(byte[] b, int off, int len) {
                body.write(b, off, len);
            }
        };

        HttpServletResponse proxy() {
            return (HttpServletResponse) Proxy.newProxyInstance(JavaExcel.class.getClassLoader(),
                    new Class<?>[]{HttpServletResponse.class}, this);
        }

        @Override
        public Object invoke(Object proxy, Method method, Object[] args) {
            return switch (method.getName()) {
                case "getOutputStream" -> stream;
                case "addHeader", "setHeader" -> {
                    headers.put((String) args[0], (String) args[1]);
                    yield null;
                }
                case "setContentType" -> {
                    contentType = (String) args[0];
                    yield null;
                }
                case "hashCode" -> System.identityHashCode(proxy);
                case "equals" -> proxy == args[0];
                case "toString" -> "CapturedResponse";
                default -> throw new UnsupportedOperationException("HttpServletResponse#" + method.getName());
            };
        }
    }

    /** 内存中的上传文件（Spring MultipartFile）。 */
    private record BytesMultipartFile(byte[] bytes, String filename) implements MultipartFile {
        @Override
        public String getName() {
            return "file";
        }

        @Override
        public String getOriginalFilename() {
            return filename;
        }

        @Override
        public String getContentType() {
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
        }

        @Override
        public boolean isEmpty() {
            return bytes.length == 0;
        }

        @Override
        public long getSize() {
            return bytes.length;
        }

        @Override
        public byte[] getBytes() {
            return bytes;
        }

        @Override
        public InputStream getInputStream() {
            return new ByteArrayInputStream(bytes);
        }

        @Override
        public void transferTo(File dest) throws java.io.IOException {
            Files.write(dest.toPath(), bytes);
        }
    }
}
