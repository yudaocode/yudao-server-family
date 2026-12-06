<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 MimeType：一个媒体类型及其 magic、root-XML、扩展名。
 */
final class MimeType
{
    /** @var list<Magic> */
    public array $magics = [];

    /** @var list<array{0: string, 1: string}> MimeType.RootXML：[命名空间, 本地名] */
    public array $rootXml = [];

    /** @var list<string> */
    public array $extensions = [];

    public bool $interpreted = false;

    public function __construct(public readonly MediaType $typ) {}

    public function name(): string
    {
        return $this->typ->toString();
    }

    /**
     * MimeType.addExtension：保持登记顺序，重复的不再加入。
     */
    public function addExtension(string $ext): void
    {
        if (!in_array($ext, $this->extensions, true)) {
            $this->extensions[] = $ext;
        }
    }

    /**
     * MimeType.getExtension：第一个登记的扩展名（含点），没有则空串。
     */
    public function getExtension(): string
    {
        return $this->extensions[0] ?? '';
    }

    public function addRootXml(string $namespaceUri, string $localName): void
    {
        if ($namespaceUri === '' && $localName === '') {
            throw new \RuntimeException('filetype: Both namespaceURI and localName cannot be empty');
        }
        $this->rootXml[] = [$namespaceUri, $localName];
    }

    /**
     * MimeType.matchesXML：空的命名空间与空串等价，本地名要求完全相等。
     */
    public function matchesXml(string $namespaceUri, string $localName): bool
    {
        foreach ($this->rootXml as [$ns, $local]) {
            if ($ns !== '') {
                if ($ns !== $namespaceUri) {
                    continue;
                }
            } elseif ($namespaceUri !== '') {
                continue;
            }
            if ($local !== '' ? $local === $localName : $localName === '') {
                return true;
            }
        }

        return false;
    }

    public function addMagic(Magic $magic): void
    {
        $this->magics[] = $magic;
    }
}
