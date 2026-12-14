import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonMappingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.exc.InvalidFormatException;
import com.fasterxml.jackson.databind.exc.MismatchedInputException;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Jackson 请求体绑定探针，生成 jackson-binding.java.out：逐行读取 jackson-binding.cases（标签、TAB、请求体），
 * 按 Spring Boot 3.5 默认 ObjectMapper（关闭 FAIL_ON_UNKNOWN_PROPERTIES）绑定 Form，
 * 失败按 GlobalExceptionHandler#methodArgumentTypeInvalidFormatExceptionHandler 换算成响应文案。
 * 请求体里的 {D:n}、{A:n}、{O:n}、{C:n} 分别展开为 n 个 1、a、[、]。
 *
 * <pre>
 * CP=jackson-databind-2.21.4.jar:jackson-core-2.21.4.jar:jackson-annotations-2.21.jar
 * javac -cp $CP -d /tmp/probe JacksonBindingProbe.java
 * java -cp $CP:/tmp/probe JacksonBindingProbe jackson-binding.cases > jackson-binding.java.out
 * </pre>
 *
 * @author HUIHUI
 */
public class JacksonBindingProbe {

    public static class Child {
        public Integer sort;
        public String name;

        @Override
        public String toString() {
            return "{sort=" + sort + " name=" + quote(name) + "}";
        }
    }

    public static class Form {
        public Long deptId;
        public Integer sort;
        public Boolean enabled;
        public String name;
        public List<Long> ids;
        public List<String> tags;
        public Child child;
        public List<Child> children;
        public Map<String, Object> m;

        @Override
        public String toString() {
            return "deptId=" + deptId + " sort=" + sort + " enabled=" + enabled + " name=" + quote(name)
                    + " ids=" + ids
                    + " tags=" + (tags == null ? null : tags.stream().map(JacksonBindingProbe::quote).collect(Collectors.toList()))
                    + " child=" + child + " children=" + children + " m=" + m;
        }
    }

    static String quote(String text) {
        return text == null ? null : "\"" + text + "\"";
    }

    static String jsonPath(JsonMappingException ex) {
        StringBuilder path = new StringBuilder();
        for (JsonMappingException.Reference reference : ex.getPath()) {
            if (reference.getFieldName() != null) {
                path.append('.').append(reference.getFieldName());
            } else if (reference.getIndex() >= 0) {
                path.append('[').append(reference.getIndex()).append(']');
            }
        }
        return path.length() > 0 && path.charAt(0) == '.' ? path.substring(1) : path.toString();
    }

    static String response(Exception ex) {
        // Spring 把 Jackson 异常包成 HttpMessageNotReadableException，处理器只看 cause 的类型
        if (ex instanceof InvalidFormatException) {
            return "400 请求参数类型错误:" + ((InvalidFormatException) ex).getValue();
        }
        if (ex instanceof MismatchedInputException) {
            String path = jsonPath((MismatchedInputException) ex);
            return path.isEmpty() ? "400 请求参数类型错误" : "400 请求参数类型错误:" + path;
        }
        return "500 " + ex.getClass().getSimpleName();
    }

    public static void main(String[] args) throws Exception {
        ObjectMapper mapper = new ObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
        List<String> out = new ArrayList<>();
        for (String line : Files.readAllLines(Path.of(args[0]))) {
            if (line.isBlank() || line.startsWith("#")) {
                continue;
            }
            int tab = line.indexOf('\t');
            String label = line.substring(0, tab);
            String body = expand(line.substring(tab + 1));
            String result;
            try {
                result = "200 " + mapper.readValue(body, Form.class);
            } catch (Exception ex) {
                String detail = ex.getMessage() == null ? "" : ex.getMessage().split("\n")[0];
                if (detail.length() > 140) {
                    detail = detail.substring(0, 140) + "…";
                }
                result = response(ex) + "  [" + ex.getClass().getSimpleName() + ": " + detail + "]";
            }
            out.add(label + "\t" + result);
        }
        out.add("# java " + System.getProperty("java.version") + ", jackson-databind "
                + com.fasterxml.jackson.databind.cfg.PackageVersion.VERSION);
        out.forEach(System.out::println);
    }

    static String expand(String body) {
        StringBuilder text = new StringBuilder();
        int i = 0;
        while (i < body.length()) {
            int start = body.indexOf('{', i);
            if (start < 0 || start + 3 > body.length() || body.charAt(start + 2) != ':'
                    || "DAOC".indexOf(body.charAt(start + 1)) < 0) {
                int next = start < 0 ? body.length() : start + 1;
                text.append(body, i, next);
                i = next;
                continue;
            }
            int end = body.indexOf('}', start);
            String unit = String.valueOf("1a[]".charAt("DAOC".indexOf(body.charAt(start + 1))));
            text.append(body, i, start).append(unit.repeat(Integer.parseInt(body.substring(start + 3, end))));
            i = end + 1;
        }
        return text.toString();
    }
}
