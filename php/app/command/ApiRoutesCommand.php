<?php

declare(strict_types=1);

namespace app\command;

use think\console\Command;
use think\console\Input;
use think\console\input\Argument;
use think\console\Output;

/**
 * 从固定 Java 的 system、infra 控制器源码生成 `app/framework/apilog/ApiRoutes.php`：每条路由的 @Tag.name、
 * @Operation.summary 与 @ApiAccessLog 配置（ApiAccessLogFilter 记录 operate_module、operate_name、operate_type 与开关
 * 的来源）。规则与 Go 的 gen_routes.go 相同，遇到没有处理的写法直接失败。
 *
 * 用法（Java 仓库只读挂载）：`php think yudao:apilog-routes /java`
 */
final class ApiRoutesCommand extends Command
{
    private const string TARGET = 'app/framework/apilog/ApiRoutes.php';
    private const array OPERATE_TYPES = ['GET' => 1, 'CREATE' => 2, 'UPDATE' => 3, 'DELETE' => 4, 'EXPORT' => 5, 'IMPORT' => 6, 'OTHER' => 0];

    protected function configure(): void
    {
        $this->setName('yudao:apilog-routes')
            ->addArgument('java', Argument::REQUIRED, '固定 Java 仓库根目录')
            ->setDescription('从 Java 控制器生成 API 访问日志的路由元数据');
    }

    protected function execute(Input $input, Output $output): int
    {
        $root = rtrim((string) $input->getArgument('java'), '/');
        $files = [];
        foreach (['yudao-module-system', 'yudao-module-infra'] as $module) {
            $iterator = new \RecursiveIteratorIterator(new \RecursiveDirectoryIterator($root . '/' . $module . '/src/main/java', \FilesystemIterator::SKIP_DOTS));
            foreach ($iterator as $file) {
                $path = $file instanceof \SplFileInfo ? $file->getPathname() : '';
                if (str_ends_with($path, 'Controller.java') && str_contains($path, '/controller/')) {
                    $files[] = $path;
                }
            }
        }
        sort($files);
        $routes = [];
        foreach ($files as $file) {
            foreach (self::parseController($file) as $key => $route) {
                if (isset($routes[$key])) {
                    throw new \RuntimeException('重复路由 ' . $key . '：' . $file);
                }
                $routes[$key] = $route;
            }
        }
        ksort($routes, SORT_STRING);
        $lines = [];
        foreach ($routes as $key => $route) {
            $lines[] = '        ' . var_export($key, true) . ' => [' . implode(', ', [
                var_export($route['module'], true),
                var_export($route['name'], true),
                $route['operateType'],
                $route['disabled'] ? 'true' : 'false',
                $route['requestDisabled'] ? 'true' : 'false',
                '[' . implode(', ', array_map(static fn(string $k): string => var_export($k, true), $route['sanitizeKeys'])) . ']',
            ]) . '],';
        }
        $source = "<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\framework\\apilog;\n\n"
            . "/**\n * 由 `php think yudao:apilog-routes <Java 仓库根目录>` 从 yudao-boot-mini-jdk17（system、infra 控制器）生成，不要手改。\n"
            . ' * 键为「HTTP 方法 + 空格 + 含 /admin-api、/app-api 前缀的 Spring 路径模式」，共 ' . count($routes) . " 条；\n"
            . " * 值为 [模块 @Tag.name, 操作名 @Operation.summary, operateType（-1 按方法推断）, enable = false, requestEnable = false, sanitizeKeys]。\n */\n"
            . "final class ApiRoutes\n{\n    /** @var array<string, array{0: string, 1: string, 2: int, 3: bool, 4: bool, 5: list<string>}> */\n"
            . "    public const array ROUTES = [\n" . implode("\n", $lines) . "\n    ];\n}\n";
        $target = $this->app->getRootPath() . self::TARGET;
        if (file_put_contents($target, $source) === false) {
            throw new \RuntimeException('写入失败：' . self::TARGET);
        }
        $output->writeln(count($files) . ' 个控制器，' . count($routes) . ' 条路由');

        return 0;
    }

    /**
     * @return array<string, array{module: string, name: string, operateType: int, disabled: bool, requestDisabled: bool, sanitizeKeys: list<string>}>
     */
    private static function parseController(string $file): array
    {
        $text = (string) file_get_contents($file);
        $classAt = strpos($text, 'public class ');
        if ($classAt === false) {
            throw new \RuntimeException($file . ' 没有 public class');
        }
        $header = substr($text, 0, $classAt);
        if (str_contains($file, '/controller/app/')) {
            $prefix = '/app-api';
        } elseif (str_contains($file, '/controller/admin/')) {
            $prefix = '/admin-api';
        } else {
            throw new \RuntimeException($file . ' 不在 controller/admin 或 controller/app 下');
        }
        if (preg_match('/@Tag\(\s*name\s*=\s*"((?:[^"\\\\]|\\\\.)*)"/', $header, $tag) !== 1) {
            throw new \RuntimeException($file . ' 没有 @Tag');
        }
        $base = preg_match('/^@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)"\s*\)/m', $header, $map) === 1 ? $map[1] : '';
        if (str_contains($header, '@ApiAccessLog')) {
            throw new \RuntimeException($file . ' 有类级 @ApiAccessLog，生成器没有处理');
        }
        $routes = [];
        $block = [];
        foreach (explode("\n", substr($text, $classAt)) as $line) {
            $signature = preg_match('/^\s{4}(public|protected|private)\s/', $line) === 1;
            if (preg_match('/^\s{4}@/', $line) === 1 || ($block !== [] && !$signature)) {
                $block[] = $line;
            } elseif ($signature) {
                $routes += self::parseMethod($file, $prefix, $base, self::unescape($tag[1]), implode("\n", $block));
                $block = [];
            }
        }

        return $routes;
    }

    /**
     * @return array<string, array{module: string, name: string, operateType: int, disabled: bool, requestDisabled: bool, sanitizeKeys: list<string>}>
     */
    private static function parseMethod(string $file, string $prefix, string $base, string $module, string $block): array
    {
        if (preg_match('/@(Get|Post|Put|Delete|Patch)Mapping(?:\(([^)]*)\))?/', $block, $mapping) !== 1) {
            if (str_contains($block, '@RequestMapping')) {
                throw new \RuntimeException($file . ' 方法级 @RequestMapping 生成器没有处理');
            }

            return [];
        }
        $method = strtoupper($mapping[1]);
        $paths = [''];
        $args = $mapping[2] ?? '';
        if (trim($args) !== '') {
            if (str_contains($args, 'method') || str_contains($args, 'params') || str_contains($args, 'consumes')) {
                throw new \RuntimeException($file . ' 映射参数生成器没有处理：' . $args);
            }
            preg_match_all('/"((?:[^"\\\\]|\\\\.)*)"/', $args, $matches);
            $paths = $matches[1];
        }
        if (preg_match('/@Operation\([^)]*?summary\s*=\s*"((?:[^"\\\\]|\\\\.)*)"/', $block, $summary) !== 1) {
            throw new \RuntimeException($file . ' 方法没有 @Operation(summary)');
        }
        $template = ['module' => $module, 'name' => self::unescape($summary[1]), 'operateType' => -1, 'disabled' => false, 'requestDisabled' => false, 'sanitizeKeys' => []];
        if (preg_match('/@ApiAccessLog\(([^)]*)\)/', $block, $access) === 1) {
            $template = self::applyAccessLog($file, $template, $access[1]);
        }
        $routes = [];
        foreach ($paths as $path) {
            $routes[$method . ' ' . self::joinPath($prefix, $base, $path)] = $template;
        }

        return $routes;
    }

    /**
     * @param array{module: string, name: string, operateType: int, disabled: bool, requestDisabled: bool, sanitizeKeys: list<string>} $route
     * @return array{module: string, name: string, operateType: int, disabled: bool, requestDisabled: bool, sanitizeKeys: list<string>}
     */
    private static function applyAccessLog(string $file, array $route, string $args): array
    {
        foreach (self::splitArgs($args) as $part) {
            $pair = explode('=', $part, 2);
            if (count($pair) !== 2) {
                throw new \RuntimeException($file . ' @ApiAccessLog 参数无法解析：' . $args);
            }
            [$name, $value] = [trim($pair[0]), trim($pair[1])];
            switch ($name) {
                case 'enable':
                    $route['disabled'] = $value === 'false';
                    break;
                case 'requestEnable':
                    $route['requestDisabled'] = $value === 'false';
                    break;
                case 'responseEnable':
                    if ($value !== 'false') {
                        throw new \RuntimeException($file . ' responseEnable=' . $value . ' 生成器没有处理');
                    }
                    break;
                case 'sanitizeKeys':
                    preg_match_all('/"((?:[^"\\\\]|\\\\.)*)"/', $value, $matches);
                    $route['sanitizeKeys'] = array_values(array_map(self::unescape(...), $matches[1]));
                    break;
                case 'operateType':
                    $first = trim(explode(',', trim($value, '{} '))[0]);
                    $first = substr($first, (int) strrpos($first, '.') + (str_contains($first, '.') ? 1 : 0));
                    $route['operateType'] = self::OPERATE_TYPES[$first] ?? throw new \RuntimeException($file . ' operateType=' . $value . ' 无法识别');
                    break;
                default:
                    throw new \RuntimeException($file . ' @ApiAccessLog(' . $name . ') 生成器没有处理');
            }
        }

        return $route;
    }

    /**
     * 按顶层逗号拆分注解参数（忽略 {} 与字符串里的逗号）。
     *
     * @return list<string>
     */
    private static function splitArgs(string $args): array
    {
        $parts = [];
        $depth = 0;
        $quoted = false;
        $start = 0;
        $length = strlen($args);
        for ($i = 0; $i < $length; $i++) {
            $char = $args[$i];
            if ($char === '"') {
                $quoted = !$quoted;
            } elseif (!$quoted && $char === '{') {
                $depth++;
            } elseif (!$quoted && $char === '}') {
                $depth--;
            } elseif (!$quoted && $char === ',' && $depth === 0) {
                $parts[] = substr($args, $start, $i - $start);
                $start = $i + 1;
            }
        }
        $parts[] = substr($args, $start);

        return $parts;
    }

    /**
     * Spring 合并类与方法的路径：各段之间补一个 /。
     */
    private static function joinPath(string $prefix, string $base, string $path): string
    {
        $result = $prefix;
        foreach ([$base, $path] as $part) {
            if ($part === '') {
                continue;
            }
            if (!str_starts_with($part, '/')) {
                $part = '/' . $part;
            }
            $result = rtrim($result, '/') . $part;
        }

        return $result;
    }

    private static function unescape(string $text): string
    {
        return strtr($text, ['\\"' => '"', '\\\\' => '\\']);
    }
}
