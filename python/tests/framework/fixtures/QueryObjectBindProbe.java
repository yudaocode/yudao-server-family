import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.web.core.handler.GlobalExceptionHandler;
import cn.iocoder.yudao.module.infra.controller.admin.job.vo.log.JobLogPageReqVO;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import org.springframework.format.annotation.DateTimeFormat;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.util.Arrays;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static cn.iocoder.yudao.framework.common.util.date.DateUtils.FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND;

/**
 * GET 查询对象经 Spring 6.2.19 ServletRequestDataBinder 绑定（`!` 默认值、`_` 标记、`[]` 空索引、下标与嵌套路径、
 * 多个值）后的字段值，以及 GlobalExceptionHandler 对绑定错误的响应。`/page` 绑定 9be291b8 的 JobLogPageReqVO，`/gen`
 * 绑定按 codegen pageReqVO.vm 写出的 VO（每个字段都有 @Schema，转换失败的目标类型按源码顺序列出全部注解）。
 * 参数文件每行一个用例（`/` 开头为完整路径，否则为 `/page` 的查询串，已按 URL 编码），输出用例、HTTP 状态与响应体。
 * 运行：classpath 依次为 9be291b8 源码现编的 yudao-common、yudao-spring-boot-starter-web 与 JobLogPageReqVO（仓内
 * target/classes 可能是旧的）、yudao-module-infra 的测试 classpath、spring-test 6.2.19，
 * `java QueryObjectBindProbe 用例文件 输出文件`；用例文件即 query_object_bind_probe.tsv 的第一列。
 *
 * @author 芋道源码
 */
public class QueryObjectBindProbe {

    @RestController
    public static class ProbeController {

        @GetMapping("/page")
        public CommonResult<Map<String, String>> page(@Valid JobLogPageReqVO reqVO) {
            Map<String, String> data = new LinkedHashMap<>();
            data.put("pageNo", String.valueOf(reqVO.getPageNo()));
            data.put("pageSize", String.valueOf(reqVO.getPageSize()));
            data.put("jobId", String.valueOf(reqVO.getJobId()));
            data.put("handlerName", String.valueOf(reqVO.getHandlerName()));
            data.put("beginTime", String.valueOf(reqVO.getBeginTime()));
            data.put("endTime", String.valueOf(reqVO.getEndTime()));
            data.put("status", String.valueOf(reqVO.getStatus()));
            return CommonResult.success(data);
        }

        @GetMapping("/gen")
        public CommonResult<Map<String, String>> gen(@Valid GenPageReqVO reqVO) {
            Map<String, String> data = new LinkedHashMap<>();
            data.put("day", String.valueOf(reqVO.getDay()));
            data.put("at", String.valueOf(reqVO.getAt()));
            data.put("clock", String.valueOf(reqVO.getClock()));
            data.put("score", String.valueOf(reqVO.getScore()));
            data.put("rate", String.valueOf(reqVO.getRate()));
            data.put("flag", String.valueOf(reqVO.getFlag()));
            data.put("name", reqVO.getName() == null ? "null" : "[" + reqVO.getName() + "]");
            data.put("pageNo", String.valueOf(reqVO.getPageNo()));
            data.put("createTime", Arrays.toString(reqVO.getCreateTime()));
            data.put("days", Arrays.toString(reqVO.getDays()));
            data.put("clocks", Arrays.toString(reqVO.getClocks()));
            return CommonResult.success(data);
        }

    }

    /**
     * 按 codegen/java/controller/vo/pageReqVO.vm 生成的字段注解：非区间字段只有 @Schema，区间字段 @Schema 在 @DateTimeFormat 之前。
     */
    public static class GenPageReqVO extends PageParam {

        @Schema(description = "日期")
        private LocalDate day;
        @Schema(description = "时间")
        private LocalDateTime at;
        @Schema(description = "时刻")
        private LocalTime clock;
        @Schema(description = "分数")
        private BigDecimal score;
        @Schema(description = "比率")
        private Double rate;
        @Schema(description = "开关")
        private Boolean flag;
        @Schema(description = "名称")
        private String name;
        @Schema(description = "创建时间")
        @DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND)
        private LocalDateTime[] createTime;
        @Schema(description = "日期区间")
        @DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND)
        private LocalDate[] days;
        @Schema(description = "时刻区间")
        @DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND)
        private LocalTime[] clocks;

        public LocalDate getDay() { return day; }
        public void setDay(LocalDate day) { this.day = day; }
        public LocalDateTime getAt() { return at; }
        public void setAt(LocalDateTime at) { this.at = at; }
        public LocalTime getClock() { return clock; }
        public void setClock(LocalTime clock) { this.clock = clock; }
        public BigDecimal getScore() { return score; }
        public void setScore(BigDecimal score) { this.score = score; }
        public Double getRate() { return rate; }
        public void setRate(Double rate) { this.rate = rate; }
        public Boolean getFlag() { return flag; }
        public void setFlag(Boolean flag) { this.flag = flag; }
        public String getName() { return name; }
        public void setName(String name) { this.name = name; }
        public LocalDateTime[] getCreateTime() { return createTime; }
        public void setCreateTime(LocalDateTime[] createTime) { this.createTime = createTime; }
        public LocalDate[] getDays() { return days; }
        public void setDays(LocalDate[] days) { this.days = days; }
        public LocalTime[] getClocks() { return clocks; }
        public void setClocks(LocalTime[] clocks) { this.clocks = clocks; }

    }

    public static void main(String[] args) throws Exception {
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new ProbeController())
                .setControllerAdvice(new GlobalExceptionHandler("probe", null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter(Jackson2ObjectMapperBuilder.json().build()))
                .build();
        List<String> queries = Files.readAllLines(Path.of(args[0]), StandardCharsets.UTF_8);
        StringBuilder out = new StringBuilder();
        for (String query : queries) {
            if (query.isEmpty() || query.startsWith("#")) {
                continue;
            }
            String uri = query.startsWith("/") ? query : "/page?" + query;
            MockHttpServletResponse response = mvc.perform(MockMvcRequestBuilders.get(URI.create(uri)))
                    .andReturn().getResponse();
            out.append(query).append('\t').append(response.getStatus()).append('\t')
                    .append(response.getContentAsString(StandardCharsets.UTF_8)).append('\n');
        }
        Files.writeString(Path.of(args[1]), out.toString(), StandardCharsets.UTF_8);
    }

}
