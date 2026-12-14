import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDateTime;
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
import cn.iocoder.yudao.module.system.controller.admin.user.vo.user.UserImportExcelVO;
import cn.iocoder.yudao.module.system.controller.admin.user.vo.user.UserRespVO;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import org.apache.fesod.sheet.FesodSheet;
import org.apache.fesod.sheet.converters.Converter;
import org.apache.fesod.sheet.converters.longconverter.LongStringConverter;
import org.apache.fesod.sheet.enums.CellDataTypeEnum;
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
 * write-template / write-export：与 ExcelUtils.write 相同的 Fesod 写入链（列宽、下拉框处理器与 Long 转文本），写到文件；
 * write-xls：同一模板写成 Excel 97-2003（BIFF）；
 * inspect：用 POI 列出工作表、单元格类型与值、样式、列宽，供与 ExcelJS 写出的文件逐格比较。输出 JSON。
 *
 * @author HUIHUI
 */
public class JavaExcel {

    /** 与 ExcelUtils.LONG_STRING_CONVERTER 相同（该字段为私有）。 */
    private static final Converter<Long> LONG_STRING_CONVERTER = new LongStringConverter() {
        @Override
        public CellDataTypeEnum supportExcelTypeKey() {
            return null;
        }
    };

    private static final ObjectMapper MAPPER = new ObjectMapper()
            .findAndRegisterModules()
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
            case "write-template" -> write(Path.of(args[1]), "用户列表", UserImportExcelVO.class, templateRows(), ExcelTypeEnum.XLSX);
            // 真正的 Excel 97-2003（BIFF）文件：Java 导入同样接受
            case "write-xls" -> write(Path.of(args[1]), "用户列表", UserImportExcelVO.class, templateRows(), ExcelTypeEnum.XLS);
            case "write-export" -> write(Path.of(args[1]), "数据", UserRespVO.class, exportRows(), ExcelTypeEnum.XLSX);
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
            while (root.getCause() != null && root.getCause() != root) {
                root = root.getCause();
            }
            result.put("error", e.getClass().getName());
            result.put("message", String.valueOf(e.getMessage()).lines().findFirst().orElse(""));
            result.put("root", root.getClass().getName() + ": " + String.valueOf(root.getMessage()).lines().findFirst().orElse(""));
        }
        return result;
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

    /** 初始化 SQL 的 system_user_sex（男 1、女 2）与 common_status（开启 0、关闭 1）。 */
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
