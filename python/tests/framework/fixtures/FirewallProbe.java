import jakarta.servlet.DispatcherType;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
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
 * 固定 Java 依赖里的 Tomcat 加 Spring Security 默认防火墙，逐个发原始请求，打印 HTTP 状态。错误页 /error 与安全过滤器的
 * 转发类型都取 Spring Boot 的默认值：转发到 /error 时防火墙会再检查一次请求方法，TRACE、CONNECT 的最终状态由此决定。
 * 不启动应用、不连库；到达 Servlet 的请求返回 200。输出：类别、请求行里的路径、查询串或方法（十六进制）、状态、
 * 响应体长度、由谁回应（connector 是 Tomcat 连接器，没有进入过滤器链；outer 是进入了过滤器链）。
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
        Filter outer = (request, response, chain) -> {
            ((HttpServletResponse) response).setHeader("X-Outer", "1");
            chain.doFilter(request, response);
        };
        WebServer server = factory.getWebServer(context -> {
            context.addServlet("ok", servlet).addMapping("/");
            // 与 CorsFilter 一样排在安全过滤器之外：响应里没有这个头，说明请求没有进入过滤器链
            context.addFilter("outer", outer)
                    .addMappingForUrlPatterns(EnumSet.of(DispatcherType.REQUEST), false, "/*");
            context.addFilter("security", proxy)
                    .addMappingForUrlPatterns(dispatchers, false, "/*");
        });
        server.start();
        System.out.println("dispatchers=" + dispatchers);
        try {
            for (byte[] target : targets()) {
                send(server.getPort(), "path", "GET".getBytes(StandardCharsets.US_ASCII), target, target);
            }
            for (byte[] query : queries()) {
                byte[] target = concat(ascii("/p/ab?"), query);
                send(server.getPort(), "query", "GET".getBytes(StandardCharsets.US_ASCII), target, query);
            }
            for (String method : List.of("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT",
                    "PROPFIND", "LOCK", "SEARCH", "PURGE", "FOO", "get", "trace")) {
                byte[] name = method.getBytes(StandardCharsets.US_ASCII);
                send(server.getPort(), "method", name, "/p/ab".getBytes(StandardCharsets.US_ASCII), name);
            }
        } finally {
            server.stop();
        }
        System.out.println("done");
        System.exit(0);
    }

    private static List<byte[]> targets() {
        List<byte[]> all = new ArrayList<>();
        // 每个字节的编码写法（大小写），每个可以出现在请求行里的原始字节
        for (int value = 0; value < 256; value++) {
            all.add(ascii(String.format("/p/a%%%02Xb", value)));
            all.add(ascii(String.format("/p/a%%%02xb", value)));
        }
        for (int value = 0x21; value < 256; value++) {
            if (value != '?') {
                all.add(new byte[]{'/', 'p', '/', 'a', (byte) value, 'b'});
            }
        }
        for (String text : List.of("%E2%80%A8", "%e2%80%a8", "%E2%80%A9", "%e2%80%a9", "%e2%80%A8", "%E2%80%A7",
                "%E2%80%AA", "%C2%85", "%E3%80%80", "%EF%BB%BF", "%E4%B8%AD", "%F0%9F%98%80", "%zz", "%4", "%", ".", "..",
                "./x", "../x", "//x", "/./x", "/../x", "/.", "/..", "/", "//", "x..y", "...")) {
            all.add(ascii("/p/a" + text));
            all.add(ascii("/p/" + text));
            all.add(ascii("/p/" + text + "/b"));
        }
        // 越过根目录的写法由 Tomcat 规范化路径时拒绝
        for (String text : List.of("/..", "/../x", "/%2e%2e/x", "/p/../../x", "/p/%2e%2e/%2E%2E/x", "/p/..;a/../../x", "/p/../..",
                "/p/a/../../x", "/p/a/../../../x", "//../x", "/./../x", "/;a/../x", "/..;a/x", "/...", "/..x", "/.", "/./", "//", "/;", "/p;a=b",
                "/p;a/../../x", "/p/a;%zz", "/p/a;%2F", "/p/a;%80", "/p/%2e%2e%2f", "/p/%252e", "p", "p/ab", "*")) {
            all.add(ascii(text));
        }
        return all;
    }

    private static List<byte[]> queries() {
        List<byte[]> all = new ArrayList<>();
        // 每个可以出现在请求行里的原始字节，再加路径里会被拒绝的编码与写法
        for (int value = 0x21; value < 256; value++) {
            all.add(new byte[]{'q', '=', 'a', (byte) value, 'b'});
        }
        for (String text : List.of("", "q=%zz", "q=%4", "q=%", "q=%80", "q=%00", "q=%0A", "q=%25", "q=%2F", "q=%5C", "q=%5B0%5D",
                "q=%7B%7D", "q=%22", "q=%E2%80%A8", "q=//x", "q=/./x", "q=/../x", "q=%2e;", "q=a?b")) {
            all.add(ascii(text));
        }
        return all;
    }

    private static byte[] concat(byte[] left, byte[] right) {
        ByteArrayOutputStream all = new ByteArrayOutputStream();
        all.writeBytes(left);
        all.writeBytes(right);
        return all.toByteArray();
    }

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static void send(int port, String kind, byte[] method, byte[] target, byte[] label) throws IOException {
        try (Socket socket = new Socket(InetAddress.getLoopbackAddress(), port)) {
            socket.setSoTimeout(60000);
            ByteArrayOutputStream request = new ByteArrayOutputStream();
            request.write(method);
            request.write(' ');
            request.write(target);
            request.write(ascii(" HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"));
            socket.getOutputStream().write(request.toByteArray());
            String response = new String(socket.getInputStream().readAllBytes(), StandardCharsets.ISO_8859_1);
            int end = response.indexOf("\r\n\r\n");
            String status = response.startsWith("HTTP/1.1 ") ? response.substring(9, 12) : "NONE";
            StringBuilder hex = new StringBuilder();
            for (byte item : label) {
                hex.append(String.format("%02x", item));
            }
            System.out.println(kind + "\t" + hex + "\t" + status + "\t" + (end < 0 ? -1 : response.length() - end - 4)
                    + "\t" + (response.contains("\r\nX-Outer: 1\r\n") ? "outer" : "connector"));
        }
    }

}
