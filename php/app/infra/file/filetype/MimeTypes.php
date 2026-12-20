<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MimeTypes（在只有 tika-core、没有额外 Detector 服务时，DefaultDetector 等价于它）。
 * 模型来自 tika-core 3.3.1 jar 里的 org/apache/tika/mime/tika-mimetypes.xml 原文（resources/，见同目录 NOTICE），
 * 每个进程（FPM 的每个 worker）首次使用时解析一次。
 */
final class MimeTypes
{
    /** MimeTypes.getMinLength()：magic 与 XML 根元素只看文件头部 64KB。 */
    public const int MAGIC_HEADER_LENGTH = 64 * 1024;

    private static ?self $default = null;

    private readonly MimeType $rootMimeType;

    private readonly MimeType $textMimeType;

    private readonly MimeType $htmlMimeType;

    private readonly MimeType $xmlMimeType;

    private readonly MediaTypeRegistry $registry;

    private readonly Patterns $patterns;

    /** @var array<string, MimeType> */
    private array $types = [];

    /** @var list<Magic> */
    private array $magics = [];

    /** @var list<MimeType> */
    private array $xmls = [];

    private function __construct()
    {
        $this->registry = new MediaTypeRegistry();
        $this->patterns = new Patterns($this->registry);
        $this->rootMimeType = new MimeType(MediaType::octetStream());
        $this->textMimeType = new MimeType(MediaType::textPlain());
        $this->htmlMimeType = new MimeType(MediaType::textHtml());
        $this->xmlMimeType = new MimeType(MediaType::applicationXml());
        $this->add($this->rootMimeType);
        $this->add($this->textMimeType);
        $this->add($this->xmlMimeType);
    }

    /**
     * MimeTypes.getDefaultMimeTypes()：首次调用时解析内嵌的 tika-mimetypes.xml。
     */
    public static function getDefault(): self
    {
        return self::$default ??= self::load(self::readResource());
    }

    private static function readResource(): string
    {
        $xml = file_get_contents(__DIR__ . '/resources/tika-mimetypes.xml');
        if ($xml === false) {
            throw new \RuntimeException('filetype: 无法读取 tika-mimetypes.xml');
        }

        return $xml;
    }

    /**
     * MimeTypesFactory.create：读取 XML 后调用 init 固定 magic 与 root-XML 的顺序。
     */
    public static function load(string $xml): self
    {
        $m = new self();
        MimeTypesReader::read($xml, $m);
        $m->init();

        return $m;
    }

    private function add(MimeType $t): void
    {
        $this->registry->addType($t->typ);
        $this->types[$t->typ->toString()] = $t;
    }

    /**
     * MimeTypes.forName：按规范化后的名字查找，没有则新建并登记。仅用于载入 XML。
     */
    public function forNameRegister(string $name): MimeType
    {
        $t = MediaType::parse($name) ?? throw new \RuntimeException('filetype: Invalid media type name: ' . $name);
        $normalised = $this->registry->normalize($t);
        if (isset($this->types[$normalised->toString()])) {
            return $this->types[$normalised->toString()];
        }
        $mime = new MimeType($t);
        $this->add($mime);

        return $mime;
    }

    /**
     * MimeTypes.forName 的查询语义，但不登记新类型（Java 会把未知类型登记进全局表，
     * 这里登记只会让表无限增长，且不影响任何识别结果）。名字格式非法时抛出 RuntimeException。
     */
    public function forName(string $name): MimeType
    {
        $t = MediaType::parse($name) ?? throw new \RuntimeException('filetype: Invalid media type name: ' . $name);

        return $this->types[$this->registry->normalize($t)->toString()] ?? new MimeType($t);
    }

    /**
     * MimeTypes.init：汇总所有类型的 magic 与 root-XML，并排序。
     */
    private function init(): void
    {
        $names = array_map('strval', array_keys($this->types));
        sort($names, SORT_STRING);
        $magics = [];
        $xmls = [];
        foreach ($names as $n) {
            $t = $this->types[$n];
            foreach ($t->magics as $magic) {
                $magics[] = $magic;
            }
            if ($t->rootXml !== []) {
                $xmls[] = $t;
            }
        }
        usort($magics, static fn(Magic $a, Magic $b): int => Magic::compare($a, $b));
        usort($xmls, static fn(MimeType $a, MimeType $b): int => StringUtils::compare($a->name(), $b->name()));
        $this->magics = $magics;
        $this->xmls = $xmls;
        $this->patterns->finish();
    }

    /**
     * MimeTypes.getMimeType(String)：先按原名，再按小写名，都不匹配则为 octet-stream。$name 必须是合法 UTF-8。
     */
    public function getMimeTypeByName(string $name): MimeType
    {
        return $this->patterns->matches($name)
            ?? $this->patterns->matches(self::javaToLowerEnglish($name))
            ?? $this->rootMimeType;
    }

    /**
     * 近似 String.toLowerCase(Locale.ENGLISH)：逐字符小写与 Java 的差别只在 U+0130（Java 展开成 i 加组合点）
     * 和词尾的希腊 sigma，后者不会出现在任何已知扩展名里。
     */
    private static function javaToLowerEnglish(string $s): string
    {
        return StringUtils::toLower(str_replace("\u{0130}", "i\u{0307}", $s));
    }

    /**
     * MimeTypes.getMimeType(byte[])：按 magic 优先级匹配，XML 与 HTML 再按根元素细分，
     * 没有任何 magic 命中时按文本统计兜底。$data 最多 64KB。
     *
     * @return list<MimeType>
     */
    public function getMimeTypes(string $data): array
    {
        if ($data === '') {
            return [$this->rootMimeType];
        }
        $result = [];
        $currentPriority = -1;
        foreach ($this->magics as $mg) {
            if ($currentPriority > 0 && $currentPriority > $mg->priority) {
                break;
            }
            if ($mg->evaluate($data)) {
                $result[] = $mg->typ;
                $currentPriority = $mg->priority;
            }
        }
        if ($result !== []) {
            foreach ($result as $i => $matched) {
                $name = $matched->name();
                if ($name !== 'application/xml' && $name !== 'text/html') {
                    continue;
                }
                $root = XmlRootExtractor::extract($data);
                if ($root !== null) {
                    foreach ($this->xmls as $t) {
                        if ($t->matchesXml($root[0], $root[1])) {
                            $result[$i] = $t;
                            break;
                        }
                    }
                } elseif ($name === 'application/xml') {
                    // XML 的 magic 优先级高于 HTML：走到这里可能是不合法 XML 的 HTML（TIKA-2419），先单独试 HTML 的 magic，
                    // 否则判为格式不正确的 XML，降为 text/plain
                    $isHtml = false;
                    foreach ($this->magics as $mg) {
                        if (!$mg->typ->typ->equals($this->htmlMimeType->typ)) {
                            continue;
                        }
                        if ($mg->evaluate($data)) {
                            $isHtml = true;
                            break;
                        }
                    }
                    $result[$i] = $isHtml ? $this->htmlMimeType : $this->textMimeType;
                }
            }

            return $result;
        }
        if (TextDetector::detectText($data, self::MAGIC_HEADER_LENGTH)) {
            return [$this->textMimeType];
        }

        return [$this->rootMimeType];
    }

    /**
     * MimeTypes.applyHint：线索类型与某个候选相同或是其子类型时，用线索替换；否则保持候选。
     *
     * @param list<MimeType> $possible
     * @return list<MimeType>
     */
    private function applyHint(array $possible, MimeType $hint): array
    {
        if ($possible === []) {
            return [$hint];
        }
        foreach ($possible as $t) {
            if ($hint->typ->equals($t->typ) || $this->registry->isSpecializationOf($hint->typ, $t->typ)) {
                return [$hint];
            }
        }

        return $possible;
    }

    /**
     * Tika.detect(byte[], name) 经 CompositeDetector 到 MimeTypes.detect 的全过程：
     * 读取头部 64KB 做 magic 匹配，再把文件名当线索细分。$resourceName 为 null 表示不带文件名（须是合法 UTF-8）。
     */
    public function detect(string $data, ?string $resourceName): MediaType
    {
        if (strlen($data) > self::MAGIC_HEADER_LENGTH) {
            $data = substr($data, 0, self::MAGIC_HEADER_LENGTH);
        }
        $possible = $this->getMimeTypes($data);

        if ($resourceName !== null) {
            [$name, $isHttp, $hasName] = self::resourceNameForHint($resourceName);
            if ($hasName) {
                $hint = $this->getMimeTypeByName($name);
                // 服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信
                if (!($isHttp && $hint->interpreted)) {
                    $possible = $this->applyHint($possible, $hint);
                }
            }
        }

        $detected = $possible === [] ? MediaType::octetStream() : $possible[0]->typ;
        // CompositeDetector：只有比 octet-stream 更具体的结果才采用
        if ($this->registry->isSpecializationOf($detected, MediaType::octetStream())) {
            return $detected;
        }

        return MediaType::octetStream();
    }

    /**
     * MimeTypes.detect 里从 resourceName 取文件名的步骤：先当 URI 解析，取解码后 path 的最后一段；
     * 不合法的 URI 直接用原字符串。
     *
     * @return array{0: string, 1: bool, 2: bool} [文件名, 是否 http(s) 地址, 是否有文件名]
     */
    private static function resourceNameForHint(string $resourceName): array
    {
        $res = UriUtils::parse($resourceName);
        if ($res === null) {
            return [$resourceName, false, true];
        }
        $isHttp = $res->scheme !== null && str_starts_with($res->scheme, 'http');
        if ($res->path === null) {
            return ['', $isHttp, false];
        }
        // '/' 是 BMP 字符，按字节找最后一个斜杠与按 UTF-16 码元等价
        $slash = strrpos($res->path, '/');
        $name = $slash === false ? $res->path : substr($res->path, $slash + 1);
        if ($name !== '') {
            return [$name, $isHttp, true];
        }

        return ['', $isHttp, false];
    }

    public function rootMimeType(): MimeType
    {
        return $this->rootMimeType;
    }

    public function registry(): MediaTypeRegistry
    {
        return $this->registry;
    }

    public function patterns(): Patterns
    {
        return $this->patterns;
    }

    /**
     * @return array<string, MimeType>
     */
    public function types(): array
    {
        return $this->types;
    }

    /**
     * @return list<Magic>
     */
    public function magics(): array
    {
        return $this->magics;
    }

    /**
     * @return list<MimeType>
     */
    public function xmls(): array
    {
        return $this->xmls;
    }
}
