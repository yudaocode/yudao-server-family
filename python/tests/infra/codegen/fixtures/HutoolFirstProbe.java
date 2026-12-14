import cn.hutool.core.util.StrUtil;

/**
 * hutool 5.8.48 StrUtil#upperFirst、lowerFirst 的实跑：全部 BMP 码元（代理项除外）里结果与输入不同的，以及补充平面首字符。
 * 每行 [码位十六进制, upperFirst 结果码位, lowerFirst 结果码位]（没有变化时为 -）。
 *
 * @author 芋道源码
 */
public class HutoolFirstProbe {

    public static void main(String[] args) {
        System.out.println("# java " + System.getProperty("java.version") + " " + System.getProperty("java.vendor"));
        for (int c = 0; c <= 0xFFFF; c++) {
            if (Character.isSurrogate((char) c)) {
                continue;
            }
            String s = String.valueOf((char) c);
            String upper = StrUtil.upperFirst(s);
            String lower = StrUtil.lowerFirst(s);
            if (!upper.equals(s) || !lower.equals(s)) {
                System.out.println(Integer.toHexString(c) + "\t" + show(s, upper) + "\t" + show(s, lower));
            }
        }
        // 补充平面：首字符是代理对时 charAt(0) 为高代理项，isLowerCase/isUpperCase 都为 false，原样返回
        String deseretSmall = new String(Character.toChars(0x10428)) + "x";
        String deseretCapital = new String(Character.toChars(0x10400)) + "x";
        System.out.println("supplementary-upperFirst-preserve=" + StrUtil.upperFirst(deseretSmall).equals(deseretSmall));
        System.out.println("supplementary-lowerFirst-preserve=" + StrUtil.lowerFirst(deseretCapital).equals(deseretCapital));
        System.out.println("codepoint-toUpperCase=" + Integer.toHexString(Character.toUpperCase(0x10428)));
        // NamingCase#toCamelCase 同样逐个 char 转换：补充平面字符的两个代理项都不变
        String small = new String(Character.toChars(0x10428));
        String capital = new String(Character.toChars(0x10400));
        System.out.println("toCamelCase(a_" + "U+10428)=" + codepoints(StrUtil.toCamelCase("a_" + small)));
        System.out.println("toCamelCase(U+10400_x)=" + codepoints(StrUtil.toCamelCase(capital + "_x")));
        System.out.println("toCamelCase(A_ǅb)=" + codepoints(StrUtil.toCamelCase("A_ǅb")));
    }

    private static String codepoints(String text) {
        StringBuilder sb = new StringBuilder();
        text.codePoints().forEach(cp -> sb.append(sb.length() == 0 ? "" : " ").append(Integer.toHexString(cp)));
        return sb.toString();
    }

    private static String show(String input, String output) {
        return output.equals(input) ? "-" : Integer.toHexString(output.codePointAt(0)) + (output.length() > 1 ? "+" : "");
    }
}
