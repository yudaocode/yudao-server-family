import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.web.core.handler.GlobalExceptionHandler;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 生成的 saveReqVO 里必填 BigDecimal、Double、Float（@NotNull(message = "xx不能为空")）经 @Valid @RequestBody 的绑定与校验。
 * classpath 同 QueryObjectBindProbe（9be291b8 源码现编的 GlobalExceptionHandler 在最前）。
 *
 * @author 芋道源码
 */
public class DecimalNotNullProbe {

    public static class SaveReqVO {
        @NotNull(message = "价格不能为空")
        private BigDecimal price;
        @NotNull(message = "比率不能为空")
        private Double rate;
        @NotNull(message = "系数不能为空")
        private Float ratio;
        public BigDecimal getPrice() { return price; }
        public void setPrice(BigDecimal price) { this.price = price; }
        public Double getRate() { return rate; }
        public void setRate(Double rate) { this.rate = rate; }
        public Float getRatio() { return ratio; }
        public void setRatio(Float ratio) { this.ratio = ratio; }
    }

    @RestController
    public static class ProbeController {
        @PostMapping("/create")
        public CommonResult<Map<String, Object>> create(@Valid @RequestBody SaveReqVO reqVO) {
            Map<String, Object> data = new LinkedHashMap<>();
            data.put("price", reqVO.getPrice() == null ? null : reqVO.getPrice().toPlainString());
            data.put("rate", String.valueOf(reqVO.getRate()));
            data.put("ratio", String.valueOf(reqVO.getRatio()));
            return CommonResult.success(data);
        }
    }

    public static void main(String[] args) throws Exception {
        ObjectMapper mapper = Jackson2ObjectMapperBuilder.json().build();
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new ProbeController())
                .setControllerAdvice(new GlobalExceptionHandler("probe", null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter(mapper))
                .build();
        String ok = "\"price\":\"1.50\",\"rate\":2.5,\"ratio\":3.5";
        List<String> values = List.of("absent", "null", "\"\"", "\" \"", "\"\\t\"", "\" 1.5 \"", "\"abc\"", "\"1e1\"", "1.5", "true", "[]", "{}", "\"null\"", "\" null \"", "\"NULL\"", "\"NaN\"", "\"Infinity\"", "\"1.5d\"", "\"0x1p3\"", "\"+1\"", "\".5\"", "\"5.\"", "\"1_000\"", "\"\uff11\"", "\" abc \"", "1.50", "1E+2", "-0", "12345678901234567890.123456789", "\"1.e5\"", "\"-1.E-5\"", "\"5.e\"", "\"1e\"", "\"1e+\"", "\".e5\"", "\"1.5e5\"", "\"1e400\"", "\"1e-400\"", "\"1e2147483647\"", "\"1e2147483648\"", "\"1e-2147483648\"", "\"1e-2147483649\"", "\"1e9999999999\"", "1e400", "1e-400", "1e2147483648", "3.4028236e38", "\"3.4028236e38\"", "\"1e39\"", "\"0.1e-45\"", "\"00012\"", "\"1e05\"");
        for (String field : List.of("price", "rate", "ratio")) {
            for (String value : values) {
                Map<String, String> body = new LinkedHashMap<>();
                body.put("price", "\"1.50\"");
                body.put("rate", "2.5");
                body.put("ratio", "3.5");
                if (value.equals("absent")) body.remove(field); else body.put(field, value);
                StringBuilder sb = new StringBuilder("{");
                body.forEach((k, v) -> { if (sb.length() > 1) sb.append(','); sb.append('"').append(k).append("\":").append(v); });
                sb.append('}');
                print(mvc, field, value, sb.toString());
            }
        }
        print(mvc, "all", "blank", "{\"price\":\"\",\"rate\":\"\",\"ratio\":\"\"}");
        print(mvc, "all", "absent", "{}");
        print(mvc, "all", "ok", "{" + ok + "}");
    }

    private static void print(MockMvc mvc, String field, String value, String body) throws Exception {
        String result;
        try {
            MockHttpServletResponse response = mvc.perform(MockMvcRequestBuilders.post("/create")
                    .contentType(MediaType.APPLICATION_JSON).content(body)).andReturn().getResponse();
            result = response.getStatus() + " " + response.getContentAsString(StandardCharsets.UTF_8);
        } catch (Exception e) {
            Throwable root = e;
            while (root.getCause() != null) root = root.getCause();
            result = "THROWN " + root.getClass().getName() + ": " + root.getMessage();
        }
        System.out.println(field + "\t" + value + "\t" + body + "\t" + result.replace('\n', ' '));
    }
}
