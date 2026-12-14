import com.fasterxml.jackson.core.exc.StreamReadException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.exc.InvalidFormatException;
import com.fasterxml.jackson.databind.exc.MismatchedInputException;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

/**
 * Jackson 2.21.4 对请求体根值的判定（字节输入，同 Spring 的 InputStream 走 UTF8StreamJsonParser）。
 * 输入文件每行一个 JSON 字面量（Java 字符串转义写法），输出：输入 TAB 分类。
 * 分类：OBJECT（绑定成功）、NULL（readValue 返回 null，Spring 报 request body 缺失）、MISMATCH、INVALID_FORMAT、PARSE、OTHER。
 *
 * @author 芋道源码
 */
public class RootProbe {

    public static class LoginReq {
        public String username;
        public String password;
    }

    public static void main(String[] args) throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        List<String> lines = Files.readAllLines(Path.of(args[0]), StandardCharsets.UTF_8);
        for (String line : lines) {
            if (line.isEmpty()) {
                continue;
            }
            String input = line.translateEscapes();
            String result;
            try {
                Object value = mapper.readValue(input.getBytes(StandardCharsets.UTF_8), LoginReq.class);
                result = value == null ? "NULL" : "OBJECT";
            } catch (InvalidFormatException e) {
                result = "INVALID_FORMAT";
            } catch (MismatchedInputException e) {
                result = "MISMATCH";
            } catch (StreamReadException e) {
                result = "PARSE";
            } catch (Exception e) {
                result = "OTHER " + e.getClass().getName();
            }
            System.out.println(line + "\t" + result);
        }
    }
}
