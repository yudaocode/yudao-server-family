import java.util.regex.Pattern;
import org.hibernate.validator.internal.constraintvalidators.bv.EmailValidator;

/**
 * 用 Hibernate Validator 8.0.3 的 EmailValidator 原类判断邮箱，手机号用 ValidationUtils.PATTERN_MOBILE 原文，@NotBlank 用 String#trim。
 * 输出 TSV：规则、JSON 字符串、结果。idn 一组是国际化域名，IDN.toASCII 的规则 Go 没有照搬，不进单测样本。
 *
 * java -cp hibernate-validator-8.0.3.Final.jar:jakarta.validation-api-3.0.2.jar:jboss-logging-3.5.3.Final.jar ValidatorProbe.java
 */
public class ValidatorProbe {

    static final Pattern MOBILE = Pattern.compile("^(?:(?:\\+|00)86)?1(?:(?:3[\\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\\d])|(?:9[0-3,5-9]))\\d{8}$");

    public static void main(String[] args) {
        String zh = "\u4e2d";
        String[] emails = {
            "a@example.com", "A.B+c@Example.COM", "a..b@example.com", ".a@example.com", "a.@example.com", "\"a b\"@example.com",
            "\"a\\\"b\"@example.com", "\"a\\b\"@example.com", "\"\"@example.com", "\"a@b\"@example.com", "a\"b@example.com", "a b@example.com", "a@@example.com",
            "@example.com", "a@", "a", " a@example.com", "a@example.com ", "a@example.com\n", "a@b", "a@b.", "a@.b", "a@b..c", "a@-b.com", "a@b-.com", "a@b--c.com",
            "a@a_b.com", "a@[127.0.0.1]", "a@[IPv6:::1]", "a@[::1]", "a@[]",
            "a@[abc]", "a@[1.2.3]", "a@[999.1.1.1]", "a@[1234.1.1.1]", "a@[ipv6:1::2]", "a@[IPv6:1:2:3:4:5:6:7:8]", "a@[IPv6:1:2]", "a@[IPv6:g::1]",
            "a@[IPv6:::ffff:1.2.3.4]", "a@[IPv6:::ffff:1.2.3.256]", "a@[IPv6:fe80::1%eth0]", "a@[IPv6:127.0.0.1]",
            "x".repeat(64) + "@example.com", "x".repeat(65) + "@example.com",
            "a@" + "x".repeat(63) + ".com", "a@" + "x".repeat(64) + ".com",
            "a@" + ("x".repeat(62) + ".").repeat(4) + "abc", "a@" + ("x".repeat(62) + ".").repeat(4) + "abcd",
            "\u4e2d\u6587@example.com", "\ud83d\ude00@example.com", "a@\ud83d\ude00.com",
        };
        String[] idn = {
            "a@\u4f8b\u5b50.\u4e2d\u56fd", "a@b\u3002c", "a@\uff21\uff22.com",
            "a@\u00df.de", "a@\u0080.com", "a@\u00a0.com", "a@\u200b.com", "a@\ufffd.com", "a@\u3000.com", "a@\ue000.com", "a@\u0378.com", "a@\u05d0a.com",
            "a@" + zh.repeat(20) + ".com", "a@" + zh.repeat(40) + ".com", "a@" + zh.repeat(56) + ".com", "a@" + zh.repeat(57) + ".com", "a@" + zh.repeat(60) + ".com",
            "a@\u4e00\u9fa5\u5f20\u738b\u674e\u8d75\u94b1\u5b59\u5468\u5434\u90d1\u51af\u9648\u891a\u536b\u848b\u6c88\u97e9\u6768\u6731\u79e6\u5c24.com",
        };
        EmailValidator validator = new EmailValidator();
        for (String email : emails) {
            print("email", email, validator.isValid(email, null));
        }
        for (String email : idn) {
            print("idn", email, validator.isValid(email, null));
        }
        for (String mobile : new String[] {"13812345678", "138\uff112345678", "\uff1138" + "12345678", "+8613812345678", "008613812345678", "14,12345678", "13812345678\n", " 13812345678", "1381234567", "19412345678"}) {
            print("mobile", mobile, MOBILE.matcher(mobile).matches());
        }
        for (String text : new String[] {"", " ", "\t\n", "\u3000", "\u00a0", "\u001f"}) {
            print("notblank", text, !text.trim().isEmpty());
        }
    }

    static void print(String rule, String text, boolean valid) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c == '"' || c == '\\') {
                out.append('\\').append(c);
            } else if (c < 0x20 || c > 0x7e) {
                out.append(String.format("\\u%04x", (int) c));
            } else {
                out.append(c);
            }
        }
        System.out.println(rule + "\t" + out + "\"\t" + valid);
    }
}
