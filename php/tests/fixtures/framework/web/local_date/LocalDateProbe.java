import cn.iocoder.yudao.framework.jackson.config.YudaoJacksonAutoConfiguration;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.exc.InvalidFormatException;
import com.fasterxml.jackson.databind.exc.MismatchedInputException;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.List;

/**
 * LocalDate 请求字段的反序列化：照 Spring Boot 与 YudaoJacksonAutoConfiguration 构建 ObjectMapper，
 * 按 GlobalExceptionHandler 的规则归类（InvalidFormatException → 400 值，MismatchedInputException → 400 路径，其余 500）。
 *
 * @author 芋道源码
 */
public class LocalDateProbe {

    public static class Holder {
        public LocalDate d;
    }

    public static void main(String[] args) throws Exception {
        YudaoJacksonAutoConfiguration config = new YudaoJacksonAutoConfiguration();
        Jackson2ObjectMapperBuilder builder = Jackson2ObjectMapperBuilder.json();
        config.ldtEpochMillisCustomizer().customize(builder);
        builder.modulesToInstall(config.timestampSupportModuleBean());
        ObjectMapper mapper = builder.build();
        List<String> lines = Files.readAllLines(Path.of(args[0]), StandardCharsets.UTF_8);
        StringBuilder out = new StringBuilder();
        for (String value : lines) {
            if (value.isEmpty()) {
                continue;
            }
            String result;
            try {
                LocalDate d = mapper.readValue("{\"d\":" + value + "}", Holder.class).d;
                result = d == null ? "NULL" : "OK " + d + " " + mapper.writeValueAsString(d);
            } catch (InvalidFormatException e) {
                result = "400 请求参数类型错误:" + e.getValue();
            } catch (MismatchedInputException e) {
                result = "400 请求参数类型错误:d";
            } catch (Exception e) {
                result = "500 " + e.getClass().getSimpleName();
            }
            out.append(value).append('\t').append(result).append('\n');
        }
        Files.writeString(Path.of(args[1]), out.toString(), StandardCharsets.UTF_8);
    }
}
