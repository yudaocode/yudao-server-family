<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * 错误日志里异常相关的列（GlobalExceptionHandler#buildExceptionLog）。PHP 按 Java 的取法对应：
 * - exception_name：异常类全名（Class#getName）；
 * - exception_message、root_cause：hutool `简称: 消息`，root cause 取 getPrevious 链的最后一个；
 * - exception_stack_trace：`类名: 消息` 加 `\tat 类::方法(文件:行)` 的调用栈（printStackTrace 的写法），按 hutool
 *   stacktraceToString 截到 3000 个 UTF-16 码元；
 * - class / file / method / line：栈顶帧（getStackTrace()[0]），即抛出位置所在的函数与抛出的文件、行。
 */
final readonly class ApiException
{
    private const int STACK_TRACE_MAX_LENGTH = 3000;

    public function __construct(
        public string $name,
        public string $message,
        public string $rootCauseMessage,
        public string $stackTrace,
        public string $className,
        public string $fileName,
        public string $methodName,
        public int $lineNumber,
    ) {}

    public static function of(\Throwable $e): self
    {
        $root = $e;
        while ($root->getPrevious() !== null) {
            $root = $root->getPrevious();
        }
        $frames = self::frames($e);
        $lines = [$e::class . ': ' . $e->getMessage()];
        foreach ($frames as [$function, $file, $line]) {
            $lines[] = "\tat " . $function . '(' . ($file === '' ? 'Unknown Source' : basename($file) . ':' . $line) . ')';
        }
        $top = $e->getTrace()[0] ?? null;

        return new self(
            $e::class,
            self::simpleMessage($e),
            self::simpleMessage($root),
            StringUtils::subPre(StringUtils::scrub(implode("\n", $lines)), self::STACK_TRACE_MAX_LENGTH),
            (string) ($top['class'] ?? ''),
            basename($e->getFile()),
            (string) ($top['function'] ?? ''),
            $e->getLine(),
        );
    }

    private static function simpleMessage(\Throwable $e): string
    {
        $class = $e::class;
        $slash = strrpos($class, '\\');

        return StringUtils::scrub(($slash === false ? $class : substr($class, $slash + 1)) . ': ' . $e->getMessage());
    }

    /**
     * 栈帧（函数, 文件, 行）：第一帧是抛出位置所在的函数与抛出的文件、行，之后每帧的文件、行取调用它的位置。
     *
     * @return list<array{0: string, 1: string, 2: int}>
     */
    private static function frames(\Throwable $e): array
    {
        $frames = [];
        $file = $e->getFile();
        $line = $e->getLine();
        foreach ($e->getTrace() as $frame) {
            $function = isset($frame['class']) ? $frame['class'] . '.' . $frame['function'] : $frame['function'];
            $frames[] = [$function, $file, $line];
            $file = $frame['file'] ?? '';
            $line = $frame['line'] ?? 0;
        }
        $frames[] = ['{main}', $file, $line];

        return $frames;
    }
}
