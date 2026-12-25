import cn.iocoder.yudao.framework.common.biz.system.dict.DictDataCommonApi;
import cn.iocoder.yudao.framework.common.biz.system.dict.dto.DictDataRespDTO;
import cn.iocoder.yudao.framework.dict.core.DictFrameworkUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.system.controller.admin.user.vo.user.UserImportExcelVO;
import com.fasterxml.jackson.core.json.JsonWriteFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.json.JsonMapper;
import org.springframework.web.multipart.MultipartFile;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStream;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/**
 * 用户导入读取 CSV 的样本：经 Java 基线 9be291b8 真实的 ExcelUtils.read(file, UserImportExcelVO.class) 读取，字典替身
 * 返回男、女与开启、关闭。
 *
 * 用法：java -Dfile.encoding=UTF-8 -cp 类路径 CsvImportProbe 输入.jsonl 输出.jsonl。类路径取自基线构建的
 * yudao-server.jar（取法见 nodejs/test/excel-compat/run.sh）。输入每行一个数组，第一项是文件内容，其中单独出现的
 * U+DC80..U+DCFF 表示原始字节 0x80..0xFF（Python surrogateescape）；输出每行为 [内容, 结果]，结果是各行的
 * [登录名称, 用户名称, 部门编号, 用户邮箱, 手机号码, 用户性别, 账号状态]，抛出异常时是根因的类名。
 *
 * @author HUIHUI
 */
public class CsvImportProbe {

    private static final ObjectMapper MAPPER = JsonMapper.builder()
            .enable(JsonWriteFeature.ESCAPE_NON_ASCII).build();

    public static void main(String[] args) throws Exception {
        DictFrameworkUtils.init(new DictStub());
        try (BufferedReader reader = Files.newBufferedReader(Path.of(args[0]));
             PrintWriter writer = new PrintWriter(Files.newBufferedWriter(Path.of(args[1])))) {
            for (String line = reader.readLine(); line != null; line = reader.readLine()) {
                String content = MAPPER.readTree(line).get(0).asText();
                writer.println(MAPPER.writeValueAsString(Arrays.asList(content, read(bytes(content)))));
            }
        }
    }

    private static Object read(byte[] content) {
        try {
            List<Object> rows = new ArrayList<>();
            for (UserImportExcelVO row : ExcelUtils.read(new BytesFile(content), UserImportExcelVO.class)) {
                rows.add(Arrays.asList(row.getUsername(), row.getNickname(), row.getDeptId(), row.getEmail(),
                        row.getMobile(), row.getSex(), row.getStatus()));
            }
            return rows;
        } catch (Exception e) {
            Throwable root = e;
            while (root.getCause() != null) {
                root = root.getCause();
            }
            return root.getClass().getSimpleName();
        }
    }

    private static byte[] bytes(String content) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        content.codePoints().forEach(point -> {
            if (point >= 0xDC80 && point <= 0xDCFF) {
                out.write(point - 0xDC00);
            } else {
                out.writeBytes(Character.toString(point).getBytes(StandardCharsets.UTF_8));
            }
        });
        return out.toByteArray();
    }

    private static class DictStub implements DictDataCommonApi {

        @Override
        public List<DictDataRespDTO> getDictDataList(String dictType) {
            return "system_user_sex".equals(dictType)
                    ? List.of(data("男", "1"), data("女", "2")) : List.of(data("开启", "0"), data("关闭", "1"));
        }

        private static DictDataRespDTO data(String label, String value) {
            DictDataRespDTO data = new DictDataRespDTO();
            data.setLabel(label);
            data.setValue(value);
            return data;
        }

    }

    private record BytesFile(byte[] content) implements MultipartFile {

        @Override
        public String getName() {
            return "file";
        }

        @Override
        public String getOriginalFilename() {
            return "users.csv";
        }

        @Override
        public String getContentType() {
            return "text/csv";
        }

        @Override
        public boolean isEmpty() {
            return content.length == 0;
        }

        @Override
        public long getSize() {
            return content.length;
        }

        @Override
        public byte[] getBytes() {
            return content;
        }

        @Override
        public InputStream getInputStream() {
            return new ByteArrayInputStream(content);
        }

        @Override
        public void transferTo(File dest) {
            throw new UnsupportedOperationException();
        }

    }

}
