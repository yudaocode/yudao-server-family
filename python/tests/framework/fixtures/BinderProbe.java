import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.List;

import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.format.support.DefaultFormattingConversionService;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.ServletRequestDataBinder;

/**
 * Spring 6.2.19 查询对象 `@DateTimeFormat LocalDateTime[]` 绑定探针：逐条输出请求参数、字段错误与绑定结果。
 *
 * @author HUIHUI
 */
public class BinderProbe {

    public static class PageReqVO {

        @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
        private LocalDateTime[] createTime;

        public LocalDateTime[] getCreateTime() {
            return createTime;
        }

        public void setCreateTime(LocalDateTime[] createTime) {
            this.createTime = createTime;
        }

        private Integer pageNo;

        public Integer getPageNo() {
            return pageNo;
        }

        public void setPageNo(Integer pageNo) {
            this.pageNo = pageNo;
        }

    }

    public static void main(String[] args) {
        String a = "2024-01-01 00:00:00", b = "2024-12-31 23:59:59", c = "2025-06-30 12:00:00";
        List<String[]> cases = List.of(
                new String[]{"createTime", a + "," + b + ",bad"},
                new String[]{"createTime", a, "createTime", b, "createTime", "bad"},
                new String[]{"createTime[0]", a, "createTime[1]", b, "createTime[2]", "bad"},
                new String[]{"createTime", a + "," + b + "," + c},
                new String[]{"createTime", a, "createTime", b, "createTime", c},
                new String[]{"createTime[0]", a, "createTime[1]", b, "createTime[2]", c},
                new String[]{"createTime[0]", "bad"},
                new String[]{"createTime[1]", "bad1", "createTime[0]", "bad0"},
                new String[]{"createTime", "bad"},
                new String[]{"createTime", a + ",bad"},
                new String[]{"createTime", "bad," + a},
                new String[]{"createTime", a, "createTime", "bad"},
                new String[]{"createTime[2]", c},
                new String[]{"createTime[3]", "bad"},
                new String[]{"createTime", ""},
                new String[]{"createTime", " "},
                new String[]{"createTime", a + ","},
                new String[]{"createTime", "," + b},
                new String[]{"createTime", a + ",," + b},
                new String[]{"createTime", a + "," + b + ","},
                new String[]{"createTime", a + "," + b + ", "},
                new String[]{"createTime", a, "createTime", b, "createTime", ""},
                new String[]{"createTime[0]", "", "createTime[1]", b},
                new String[]{"createTime[0]", a, "createTime[1]", b, "createTime[2]", ""},
                new String[]{"createTime", a, "createTime[1]", b},
                new String[]{"createTime", "bad", "createTime[1]", b},
                new String[]{"createTime[01]", b},
                new String[]{"createTime[255]", a},
                new String[]{"createTime[256]", a},
                new String[]{"createTime[300]", "bad"},
                new String[]{"createTime[-1]", a},
                new String[]{"createTime[x]", a},
                new String[]{"createTime[]", a + "," + b + ",bad"},
                new String[]{"createTime", "2024-01-01T00:00:00," + b + ",2025-02-30 00:00:00"},
                new String[]{"createTime", a + "," + b + ",2025-02-30 00:00:00"},
                new String[]{"createTime", a + "," + b + ",2025-1-1 00:00:00"},
                new String[]{"createTime", a + "," + b + ", " + c},
                new String[]{"createTime", a + "," + b + "," + c + ",bad"},
                new String[]{"createTime", "bad", "createTime", a},
                new String[]{"createTime", a + "," + b, "createTime", c},
                new String[]{"createTime", a, "createTime", " " + c},
                new String[]{"createTime", a, "createTime", " bad "},
                new String[]{"createTime[0]", " bad "},
                new String[]{"createTime[0]", " " + a + " "},
                new String[]{"createTime[0]", "bad", "createTime[0]", a},
                new String[]{"createTime[0]", a, "createTime[0]", "bad"},
                new String[]{"createTime", "2024-01-01T00:00:00"},
                new String[]{"createTime", "2024-01-01T00:00:00,2024-12-31T23:59:59,2025-06-30T12:00"},
                new String[]{"createTime", " " + a + " , " + b + " "},
                new String[]{"createTime", " bad "},
                new String[]{"createTime[+1]", a},
                new String[]{"createTime[2147483648]", a},
                new String[]{"createTime[10]", "bad10", "createTime[2]", "bad2"},
                new String[]{"createTime[0]", a, "createTime", "bad"},
                new String[]{"pageNo", "x", "createTime", "bad"},
                new String[]{"createTime", "bad,"},
                new String[]{"createTime[0]", a + "," + b},
                new String[]{"createTime[1]", "bad", "createTime", a + "," + b + ",bad3"},
                new String[]{"createTime[]", a, "createTime[]", "bad"},
                new String[]{"createTime", a + ",bad", "createTime", b}
        );
        DefaultFormattingConversionService conversionService = new DefaultFormattingConversionService();
        for (String[] pairs : cases) {
            MockHttpServletRequest request = new MockHttpServletRequest("GET", "/x");
            StringBuilder query = new StringBuilder();
            for (int i = 0; i < pairs.length; i += 2) {
                request.addParameter(pairs[i], pairs[i + 1]);
                query.append(i == 0 ? "" : "&").append(pairs[i]).append('=').append(pairs[i + 1]);
            }
            PageReqVO target = new PageReqVO();
            ServletRequestDataBinder binder = new ServletRequestDataBinder(target, "pageReqVO");
            binder.setConversionService(conversionService);
            String outcome;
            try {
                binder.bind(request);
                FieldError first = binder.getBindingResult().getFieldError();
                outcome = first == null ? "OK " + Arrays.toString(target.getCreateTime())
                        : "ERR count=" + binder.getBindingResult().getFieldErrorCount() + " field=" + first.getField()
                        + " msg=" + first.getDefaultMessage();
            } catch (RuntimeException e) {
                outcome = "EXC " + e.getClass().getName() + ": " + e.getMessage();
            }
            System.out.println(query + "\t" + outcome);
        }
    }

}
