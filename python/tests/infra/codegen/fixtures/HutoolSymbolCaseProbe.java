import cn.hutool.core.util.StrUtil;

/**
 * hutool 5.8.48 NamingCase#toSymbolCase（StrUtil.toUnderlineCase、toSymbolCase）的实跑：逐个 UTF-16 码元判断
 * Character.isUpperCase(char)、isLowerCase(char)。输出三类行：
 * <ul>
 *     <li>U、L：全部 BMP 码元（代理项除外）里 isUpperCase、isLowerCase 为真的区间（十六进制，首尾相同时只写一个）</li>
 *     <li>S：样例 [输入码位, toUnderlineCase 结果码位, toSymbolCase(-) 结果码位]，码位以空格分隔</li>
 * </ul>
 *
 * @author 芋道源码
 */
public class HutoolSymbolCaseProbe {

    public static void main(String[] args) {
        System.out.println("# java " + System.getProperty("java.version") + " " + System.getProperty("java.vendor"));
        ranges("U", true);
        ranges("L", false);
        String[] samples = {
                "DictType", "Demo01Contact", "ABCDef", "ABC", "aBC", "aB1c", "a1B", "_Abb", "_AB", "studentId", "URL",
                "userName", "user_name", "A", "a", "Ab", "aB", "AbC", "ǅa", "aǅb", "Ⓐbc", "aⒶ", "aⒶb", "xⓐY", "ÀÉ",
                "aΣb", "aΣ", "ꟶa", "aꟶ", "İa", "aİb",
                cp(0x10400) + "x", "x" + cp(0x10400), "x" + cp(0x10400) + "y", cp(0x10428) + "A", "a" + cp(0x10428) + "B",
                "A" + cp(0x10428), "a" + cp(0x10400) + "B", "aB" + cp(0x10428), "AB" + cp(0x10428), "x" + cp(0x1D400) + "Y",
                cp(0x1D41A) + "B", "a_" + cp(0x10400) + "x", "_" + cp(0x10400), cp(0x10400) + cp(0x10428), "aB" + cp(0x1F600),
        };
        for (String sample : samples) {
            System.out.println("S\t" + codepoints(sample) + "\t" + codepoints(StrUtil.toUnderlineCase(sample))
                    + "\t" + codepoints(StrUtil.toSymbolCase(sample, '-')));
        }
    }

    private static void ranges(String tag, boolean upper) {
        int start = -1;
        for (int c = 0; c <= 0x10000; c++) {
            boolean hit = c <= 0xFFFF && !Character.isSurrogate((char) c)
                    && (upper ? Character.isUpperCase((char) c) : Character.isLowerCase((char) c));
            if (hit && start < 0) {
                start = c;
            } else if (!hit && start >= 0) {
                int end = c - 1;
                System.out.println(tag + "\t" + Integer.toHexString(start)
                        + (end == start ? "" : "-" + Integer.toHexString(end)));
                start = -1;
            }
        }
    }

    private static String cp(int codePoint) {
        return new String(Character.toChars(codePoint));
    }

    private static String codepoints(String text) {
        StringBuilder sb = new StringBuilder();
        text.codePoints().forEach(cp -> sb.append(sb.length() == 0 ? "" : " ").append(Integer.toHexString(cp)));
        return sb.toString();
    }
}
