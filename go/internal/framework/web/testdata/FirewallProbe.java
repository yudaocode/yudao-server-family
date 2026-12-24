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
import java.util.List;
import org.springframework.boot.autoconfigure.security.SecurityProperties;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.boot.web.server.ErrorPage;
import org.springframework.boot.web.server.WebServer;
import org.springframework.security.web.DefaultSecurityFilterChain;
import org.springframework.security.web.FilterChainProxy;
import org.springframework.security.web.util.matcher.AnyRequestMatcher;

/**
 * 生成 firewall_java_probe.tsv：Java 9be291b8 依赖里的 Tomcat 10.1.55 加 Spring Security 6.5.11 默认防火墙，逐条发原始请求。
 * 错误页与安全过滤器的转发类型取 Spring Boot 默认值，TRACE 的最终状态由转发到 /error 后的第二次检查决定。
 * 不启动应用、不连库，到达 Servlet 的请求返回 200。输出：方法、请求行里的地址（十六进制）、状态，200 响应带 Allow 时再加一列；
 * 其它状态的 Allow 取决于这里的 Servlet，不输出。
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
        server.stop();
        System.exit(0);
    }

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static void send(int port, String method, byte[] target) throws IOException {
        try (Socket socket = new Socket(InetAddress.getLoopbackAddress(), port)) {
            socket.setSoTimeout(60000);
            ByteArrayOutputStream request = new ByteArrayOutputStream();
            request.write(ascii(method + " "));
            request.write(target);
            request.write(ascii(" HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"));
            socket.getOutputStream().write(request.toByteArray());
            String response = new String(socket.getInputStream().readAllBytes(), StandardCharsets.ISO_8859_1);
            StringBuilder hex = new StringBuilder();
            for (byte item : target) {
                hex.append(String.format("%02x", item));
            }
            String status = response.substring(9, 12);
            String allow = response.lines().takeWhile(line -> !line.isEmpty()).filter(line -> line.startsWith("Allow: "))
                    .map(line -> "\t" + line.substring(7)).findFirst().orElse("");
            System.out.println("PROBE\t" + method + "\t" + hex + "\t" + status + ("200".equals(status) ? allow : ""));
        }
    }

}
