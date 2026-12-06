import java.lang.annotation.Annotation;

import org.hibernate.validator.internal.constraintvalidators.AbstractEmailValidator;

/**
 * Hibernate Validator 8.0.3 @Email 探针：逐条输出「JSON 转义的输入\t是否合法」。
 *
 * @author HUIHUI
 */
public class EmailProbe {

    public static void main(String[] args) {
        String a63 = "a".repeat(63);
        String[] cases = {
                // IP 字面量
                "a@[IPv6:::1]", "a@[deadbeef]", "a@[1.2.3.4]", "a@[1.2.3]", "a@[999.1.1.1]", "a@[1.2.3.4.5]",
                "a@[ipv6:::1]", "a@[IPV6:::1]", "a@[IPv6:2001:db8::1]", "a@[IPv6:2001:DB8:0:0:0:0:0:1]",
                "a@[IPv6:fe80::1%eth0]", "a@[IPv6:::ffff:1.2.3.4]", "a@[IPv6:1:2:3:4:5:6:7:8:9]", "a@[::1]",
                "a@[IPv6:]", "a@[ıPv6:::1]", "a@[1.2.3.4", "a@1.2.3.4", "a@[IPv6:::1]x", "a@[IPv6:12345::1]",
                "a@[IPv6:1::2::3]", "a@[IPv6:::1.2.3.4]", "a@[1.2.3.a]",
                // 普通域名
                "a@b", "a@b.c", "a@b-c.d", "a@b--c.d", "a@-b.c", "a@b-.c", "a@b..c", "a@b.c.", "a@.b", "a@", "@b",
                "", "ab", "a@b@c", "\"a@b\"@c", "a@b_c.d", "a@b!c", "a@b c", "A@B.COM", "a@xn--abc.com",
                "a@" + a63, "a@" + a63 + "a", "a@" + a63 + "." + a63 + "." + a63 + "." + "a".repeat(63),
                "a@" + a63 + "." + a63 + "." + a63 + "." + "a".repeat(64),
                "a@" + a63 + "." + a63 + "." + a63 + "." + "a".repeat(62),
                "a@" + "b.".repeat(127) + "c", "a@" + "b.".repeat(128) + "c",
                // 非 ASCII 域名（IDN.toASCII：nameprep、punycode、未分配码位）
                "a@例子.测试", "a@ｅxample.com", "a@例子。测试",
                "a@😀.com", "a@ࡰ.com", "a@ü", "a@xn--ü.com", "a@" + "例".repeat(20),
                "a@" + "例".repeat(30), "a@­.com", "a@b­c.com", "a@אa.com", "a@א.com",
                "a@\ud800.com", "a@Ω.com", "a@ß.de", "a@K.com", "a@。", "a@b．c",
                "a@ȡ.com", "a@ȷ.com", "a@一龥.cn", "a@龦.cn", "a@鿿.cn",
                "a@b。。c", "a@。b", "a@b。", "a@．", "a@｡", "a@b..", "a@" + "例".repeat(17) + "a",
                "a@" + "b".repeat(250) + "。c", "a@" + "ü".repeat(10) + ".com",
                // 本地部分
                "a.b@c", ".a@c", "a.@c", "a..b@c", "\"a b\"@c", "\"a\\\"b\"@c", "\"\"@c", "a".repeat(64) + "@c",
                "a".repeat(65) + "@c", "é@c", "😀@c", "\ud800@c", "a+b@c", "a(b)@c", "a b@c",
                "ı@c", "k@c", "K@c",
        };
        for (String value : cases) {
            boolean valid = new AbstractEmailValidator<Annotation>().isValid(value, null);
            System.out.println(escape(value) + "\t" + valid);
        }
    }

    private static String escape(String value) {
        StringBuilder out = new StringBuilder();
        for (char c : value.toCharArray()) {
            if (c == '\\' || c == '"') {
                out.append('\\').append(c);
            } else if (c < 0x20 || c > 0x7e) {
                out.append(String.format("\\u%04x", (int) c));
            } else {
                out.append(c);
            }
        }
        return out.toString();
    }

}
