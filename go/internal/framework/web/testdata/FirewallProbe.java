import jakarta.servlet.DispatcherType;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.EnumSet;
import java.util.HexFormat;
import java.util.List;
import org.springframework.boot.autoconfigure.security.SecurityProperties;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.boot.web.server.ErrorPage;
import org.springframework.boot.web.server.WebServer;
import org.springframework.security.web.DefaultSecurityFilterChain;
import org.springframework.security.web.FilterChainProxy;
import org.springframework.security.web.util.matcher.AnyRequestMatcher;

/**
 * 生成 firewall_java_probe.tsv 与 firewall_java_host.tsv：Java 9be291b8 依赖里的 Tomcat 10.1.55 加 Spring Security 6.5.11 默认防火墙，逐条发原始请求。
 * 错误页与安全过滤器的转发类型取 Spring Boot 默认值，TRACE 的最终状态由转发到 /error 后的第二次检查决定。
 * 不启动应用、不连库，到达 Servlet 的请求返回 200。输出：方法、请求行里的地址（十六进制）、状态，带 Allow 时再加一列。
 * Allow 只输出 200 响应与地址为 * 的请求（由连接器写入），其它的取决于这里的 Servlet。Host 头的样本在地址后多一列 Host（十六进制）。
 *
 * @author HUIHUI
 */
public class FirewallProbe {

    public static void main(String[] args) throws Exception {
        TomcatServletWebServerFactory factory = new TomcatServletWebServerFactory(0);
        factory.setAddress(InetAddress.getLoopbackAddress());
        factory.addErrorPages(new ErrorPage("/error"));
        EnumSet<DispatcherType> dispatchers = EnumSet.noneOf(DispatcherType.class);
        new SecurityProperties().getFilter().getDispatcherTypes()
                .forEach(type -> dispatchers.add(DispatcherType.valueOf(type.name())));
        FilterChainProxy proxy = new FilterChainProxy(new DefaultSecurityFilterChain(AnyRequestMatcher.INSTANCE));
        proxy.afterPropertiesSet();
        HttpServlet servlet = new HttpServlet() {
            @Override
            protected void service(HttpServletRequest req, HttpServletResponse resp) throws IOException {
                resp.getOutputStream().write("ok".getBytes(StandardCharsets.UTF_8));
            }
        };
        WebServer server = factory.getWebServer(context -> {
            context.addServlet("ok", servlet).addMapping("/");
            context.addFilter("security", proxy).addMappingForUrlPatterns(dispatchers, false, "/*");
        });
        server.start();
        int port = server.getPort();
        // 每个字节的编码写法；每个能写进请求行的原始字节，分别放在路径与查询串里
        for (int value = 0; value < 256; value++) {
            send(port, "GET", ascii(String.format("/p/a%%%02Xb", value)));
            send(port, "GET", ascii(String.format("/p/a%%%02xb", value)));
            send(port, "GET", ascii(String.format("/p/ab?q=a%%%02xb", value)));
            if (value > ' ') {
                send(port, "GET", new byte[]{'/', 'p', '/', 'a', (byte) value, 'b'});
                send(port, "GET", new byte[]{'/', 'p', '?', 'q', '=', (byte) value, 'b'});
            }
        }
        for (String text : List.of("%E2%80%A8", "%e2%80%a8", "%E2%80%A9", "%e2%80%A8", "%E2%80%A7", "%E2%80%AA", "%C2%85",
                "%E3%80%80", "%EF%BB%BF", "%EF%BF%BF", "%E4%B8%AD", "%F0%9F%98%80", "%F4%8F%BF%BF", "%F4%90%80%80", "%C0%AE",
                "%E0%80%AF", "%ED%A0%80", "%E2%80", "%zz", "%4", "%", ".", "..", "./x", "../x", "//x", "/./x", "/../x", "/.",
                "/..", "/", "//", "x..y", "...", ".hidden")) {
            send(port, "GET", ascii("/p/a" + text));
            send(port, "GET", ascii("/p/" + text));
            send(port, "GET", ascii("/p/" + text + "/b"));
            send(port, "GET", ascii("/p?q=" + text));
        }
        for (String method : List.of("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT", "PROPFIND",
                "LOCK", "SEARCH", "PURGE", "FOO", "get", "trace")) {
            send(port, method, ascii("/p/ab"));
        }
        // 不以 / 开头的请求目标：*、绝对形式、其它协议
        send(port, "OPTIONS", ascii("*"));
        for (String target : List.of("*", "http://localhost/p/ab", "HTTP://localhost/p/ab?q=1", "https://localhost/p/ab", "http://localhost",
                "http://localhost/p/./ab", "http://localhost/../ab", "http:/p/ab", "ws://localhost/p/ab", "ftp://localhost/p/ab", "p/ab")) {
            send(port, "GET", ascii(target));
        }
        // 绝对形式里的主机与 Host 头（固定为 localhost）、用户信息
        for (String authority : List.of("other", "localhost:80", "LOCALHOST", "user:pass@localhost", "user@other", "us%20er@localhost",
                "us%zzer@localhost", "us%4@localhost")) {
            send(port, "GET", ascii("http://" + authority + "/p/ab"));
        }
        send(port, "OPTIONS", ascii("*?q=1"));
        sendHosts(port);
        server.stop();
        System.exit(0);
    }

    private static void sendHosts(int port) throws IOException {
        // 每个能写进请求头的原始字节放在主机中间；可打印字符另放在开头、结尾、端口与 IPv6 里
        for (int value = 0; value < 256; value++) {
            if (value != '\r' && value != '\n') {
                sendHost(port, "GET", "/p/ab", "a" + (char) value + "b");
            }
            if (value > ' ' && value < 0x7f) {
                for (String host : List.of("?b", "a?", "localhost:8?", "[?::1]", "[::1]?")) {
                    sendHost(port, "GET", "/p/ab", host.replace('?', (char) value));
                }
            }
        }
        for (String host : List.of("", "localhost", "LOCALHOST", "a.b.c", "my-host.example.com:48080", "a..b", ".a", ".", "a.", "a..", "a.b.",
                "a.:80", "-", "a--b", "a-.b", "a.-b", "a-:80", "a-1.b-2.c3", "a_b:80", "xn--", "xn--a", "a".repeat(64), "a.".repeat(200) + "a",
                "localhost:", "localhost:0", "localhost:80", "localhost:65535", "localhost:65536", "localhost:99999", "localhost:8a", "localhost:a8",
                "localhost:+1", "localhost:-1", "localhost: 80", "localhost:80:80", "localhost:80:", "localhost::80", "localhost:00000000000080",
                "localhost:2147483647", "localhost:2147483648", "localhost:4294967295", "localhost:4294967376", "localhost:99999999999999999999",
                ":80", ":", "1", "1a", "1.2.3", "1.2.3.", "1..2", "127.0.0.1", "127.0.0.1:48080", "1.2.3.4:", "1.2.3.4.", "1.2.3.4.5", "1.2.3.4a",
                "01.2.3.4", "256.1.1.1", "999.1.1.1:80", "1-2.3", "1.2.3.-4", "user@localhost", "localhost/", "localhost,localhost",
                "localhost, localhost", "a%41", "[", "[]", "[:]", "[::]", "[:::]", "[::1]", "[::1]:", "[::1]:80", "[::1]:99999", "[::1]:8a",
                "[::1]:2147483648", "[::1]x", "[::1", "::1", "[:1]", "[1:]", "[:::1]", "[1::]", "[1:2]", "[1::2::3]", "[ABCD::ef]", "[12345::]",
                "[1:2:3:4:5:6:7:8]", "[1:2:3:4:5:6:7]", "[1:2:3:4:5:6:7:8:9]", "[1:2:3:4:5:6:7::]", "[::2:3:4:5:6:7:8]", "[1::3:4:5:6:7:8]",
                "[1:2:3:4::5:6:7:8]", "[::ffff:1.2.3.4]", "[::ffff:1.2.3.4]:80", "[::1.2.3.4]", "[::ffff:1.2.3]", "[::ffff:1.2.3.256]",
                "[::ffff:01.2.3.4]", "[::ffff:1.2.3.4.5]", "[1.2.3.4]", "[1:2:3:4:5:6:1.2.3.4]", "[1:2:3:4:5:6:7:1.2.3.4]",
                "[1:2:3:4:5::1.2.3.4]", "[1:2:3:4:5:6::1.2.3.4]", "[1:2:3:4:1.2.3.4]", "[::1.2.3.4:5]", "[::1.2.3.4:]", "[::1.2.3.4:",
                "[::1.2.3.4::80", "[::1%en0]", "[fe80::1%25en0]", "[v1.a]",
                "[::ffff:1.2.3.4:", "[1:2:3:4:5:6:1.2.3.4:", "[1:2:3:4:5::1.2.3.4:", "[1:2:3:4:5:6::1.2.3.4:", "[1:2:3:4:1.2.3.4:", "[1::2::1.2.3.4:",
                "[::1.2.3.4", "[::1.2.3.4::", "[::1.2.3.4:::", "[::1.2.3.4:a", "[::1.2.3.4:80", "[::1.2.3.4]::", "[::1.2.3:", "[::1.2.3.:", "[::1.2.3.4.:",
                "[::1.2.3.4.5:", "[::1.2.3.256:", "[::01.2.3.4:", "[::a.2.3.4:", "[1.2.3.4:", "[::1:", "[::", "[::.1:", "[:",
                "[::1.2.3", "[::1.2.3:80", "[::1.2.3:8a", "[::1.2.3:2147483647", "[::1.2.3:2147483648", "[::1.2.3:80:80", "[::1.2..3:", "[::1.2.3-a:",
                "[::1.2.3.256", "[::1.2.3.256:80", "[::1.2.3.256]", "[::1.2.3.256_", "[::1.2.3.256.a-b.com:80", "[::1.2.3.4.5", "[::1.2.3.4.5:80",
                "[::256.1", "[::1234.com", "[::12345.com", "[::0.1:", "[::00.1:", "[1:2:3:4:5:6:1.2.3:", "[1:2:3:4:5:6:7:256.1", "[::999g.1",
                "[::1%en0:1.2.3.4:", "[::1%en0:1.2.3:80", "[fe80::1%25en0:1.2.3.256", "[::%:1.2.3.4:", "[::1%1.2.3.4:", "[%::1.2.3.4:",
                "[::%1.2.3.4:", "[::1.2.3.4%en0:", "[::1.2.3.256%en0")) {
            sendHost(port, "GET", "/p/ab", host);
        }
        sendHost(port, "OPTIONS", "*", "a{b");
        // 其它方法与地址写法
        for (String host : List.of("a_b", "a..b", "localhost:8a", "a.", "localhost:48080", "[::1.2.3.4:", "")) {
            for (String method : List.of("HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT", "PROPFIND")) {
                sendHost(port, method, "/p/ab", host);
            }
            sendHost(port, "OPTIONS", "*", host);
            sendHost(port, "GET", "*", host);
            sendHost(port, "GET", "/p/./ab", host);
            sendHost(port, "GET", "/p/a%2Fb", host);
            if (!host.isEmpty()) {
                sendHost(port, "GET", "http://" + host + "/p/ab", host);
            }
        }
    }

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static void send(int port, String method, byte[] target) throws IOException {
        System.out.println("PROBE\t" + method + "\t" + hex(target) + "\t" + exchange(port, method, target, ascii("localhost")));
    }

    /** host 的每个字符是一个字节。 */
    private static void sendHost(int port, String method, String target, String host) throws IOException {
        byte[] value = host.getBytes(StandardCharsets.ISO_8859_1);
        System.out.println("HOST\t" + method + "\t" + hex(ascii(target)) + "\t" + hex(value) + "\t"
                + exchange(port, method, ascii(target), value));
    }

    private static String hex(byte[] bytes) {
        return HexFormat.of().formatHex(bytes);
    }

    /** 返回状态，200 响应或地址为 * 时带 Allow 再加一列。 */
    private static String exchange(int port, String method, byte[] target, byte[] host) throws IOException {
        try (Socket socket = new Socket(InetAddress.getLoopbackAddress(), port)) {
            socket.setSoTimeout(60000);
            ByteArrayOutputStream request = new ByteArrayOutputStream();
            request.write(ascii(method + " "));
            request.write(target);
            request.write(ascii(" HTTP/1.1\r\nHost: "));
            request.write(host);
            request.write(ascii("\r\nConnection: close\r\n\r\n"));
            socket.getOutputStream().write(request.toByteArray());
            String response = new String(socket.getInputStream().readAllBytes(), StandardCharsets.ISO_8859_1);
            String status = response.substring(9, 12);
            String allow = response.lines().takeWhile(line -> !line.isEmpty()).filter(line -> line.startsWith("Allow: "))
                    .map(line -> "\t" + line.substring(7)).findFirst().orElse("");
            return status + ("200".equals(status) || "*".equals(new String(target, StandardCharsets.ISO_8859_1)) ? allow : "");
        }
    }

}
