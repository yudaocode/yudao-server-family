<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\config\YudaoConfig;
use app\framework\db\Transactions;
use app\framework\exception\ServiceException;
use app\framework\web\HttpUtils;
use app\framework\web\LongList;
use app\framework\web\PageParam;
use app\infra\ErrorCode;
use app\infra\file\filetype\FileTypes;
use think\db\ConnectionInterface;

/**
 * 文件（Java FileServiceImpl）：上传、前端直传登记、预签名、下载与文件记录的查询、删除。
 *
 * 上传的一致性（php/AGENTS.md 第 9、13 节）：DB 存储器的内容行与文件记录在同一事务里写入，登记失败时不留内容行
 * （Java 分两次提交，同 Go）；其它存储器（LOCAL、FTP、SFTP、S3）先写对象再登记，登记失败时补偿删除对象，同一路径
 * 仍有在用记录时保留（同 Rust；Java 留下对象）。跨资源没有原子性，补偿失败只留下孤儿对象。
 *
 * 删除的一致性收紧（同 Go，php/AGENTS.md 第 13 节）：
 * - 先按顺序校验全部文件的路径与配置、取得各自的存储器，任一不通过时什么都不删；错误与 Java 逐个删除时第一个出错的
 *   文件相同。Java 逐个删到出错为止，已删的存储内容不恢复，记录全部保留。
 * - 在一个事务里逻辑删除记录：DB 存储器的内容行同在事务里，一起提交或回滚（Java 两者分开提交）；其它存储器（LOCAL）
 *   的内容在库里的部分都成功后、提交前逐个删除，删除失败时库里的改动回滚、已删的磁盘文件不恢复；提交失败时磁盘文件
 *   已删而记录保留（跨资源，没有原子性）。
 */
final class FileService
{
    /** FileServiceImpl.ALLOWED_FILE_TYPES：允许上传的文件类型（按内容与文件名识别的结果精确匹配）。 */
    private const array ALLOWED_FILE_TYPES = [
        // 图片
        'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/bmp', 'image/vnd.microsoft.icon', 'image/tiff',
        'image/avif', 'image/heic', 'image/heif', 'image/svg+xml',
        // 文档
        'application/pdf', 'text/plain', 'text/csv', 'text/markdown', 'text/html', 'application/xhtml+xml',
        'application/xml', 'application/json', 'application/epub+zip', 'message/rfc822', 'application/vnd.ms-outlook',
        'application/msword', 'application/vnd.ms-excel', 'application/vnd.ms-powerpoint',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation',
        // 压缩包
        'application/zip', 'application/x-rar-compressed', 'application/x-7z-compressed', 'application/gzip',
        // 音视频
        'audio/mpeg', 'audio/vnd.wave', 'audio/vorbis', 'audio/ogg', 'audio/opus', 'audio/mp4', 'audio/webm',
        'audio/x-aac', 'audio/x-flac', 'audio/amr', 'audio/x-ms-wma', 'video/mp4', 'video/quicktime', 'video/x-msvideo',
        'video/webm', 'video/x-ms-wmv', 'video/x-flv', 'application/x-matroska', 'video/x-matroska',
    ];

    /** FileServiceImpl.ALLOWED_BINARY_EXTENSIONS：识别为 application/octet-stream 时仍允许的扩展名。 */
    private const array ALLOWED_BINARY_EXTENSIONS = ['bin'];

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly FileRepository $files,
        private readonly FileConfigService $configs,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * FileServiceImpl#createFile(InputStream, name, directory, type, size)：不信任客户端的类型，按内容头部与文件名识别，
     * 校验后写入主配置的存储器并登记 infra_file，返回访问 URL。原文件名为空时按内容的 SHA-256 命名。
     */
    public function createFile(?int $operator, string $name, string $content, ?string $directory): string
    {
        FilePathUtils::validateFileName($name);
        if ($content === '') {
            throw ServiceException::of(ErrorCode::fileIsEmpty());
        }
        if ($name === '') {
            $name = hash('sha256', $content);
        }
        $type = FileTypeUtils::getMineType($content, $name);
        self::validateContentType($type, $name);
        $name = self::appendExtension($name, $type);
        $path = $this->generateUploadPath($name, $directory);
        $client = $this->configs->getMasterFileClient();
        $row = ['config_id' => $client->id(), 'name' => $name, 'path' => $path, 'type' => $type, 'size' => strlen($content)];

        return $this->saveFile($operator, $client, $content, $row);
    }

    /**
     * FileServiceImpl#presignPutUrl：校验路径与文件名类型后，取主配置的预签名上传地址与访问地址（FilePresignedUrlRespVO）。
     * 只有 S3 支持预签名，其它存储器同 Java 抛 UnsupportedOperationException，按系统异常。
     *
     * @return array{configId: int, uploadUrl: string, url: string, path: string}
     */
    public function presignPutUrl(string $name, ?string $directory): array
    {
        $path = $this->generateUploadPath($name, $directory);
        self::validateFileType($name);
        $client = $this->configs->getMasterFileClient();
        $uploadUrl = $client->presignPutUrl($path);
        $url = $client->presignGetUrl($path, null);

        return ['configId' => $client->id(), 'uploadUrl' => $uploadUrl, 'url' => $url, 'path' => $path];
    }

    /**
     * FileServiceImpl#createFile(FileCreateReqVO)：前端直传后登记文件。路径与原文件名的类型必须一致且允许上传，类型以
     * 服务端按文件名识别的为准；URL 去掉用户信息、查询串与片段（HttpUtils#removeUrlQuery）。不校验配置编号与大小。
     */
    public function createFileRecord(?int $operator, FileCreateReqVO $req): int
    {
        FilePathUtils::validatePath($req->path);
        FilePathUtils::validateFileName($req->name);
        $type = self::validateFileType($req->name);
        if ($type !== self::validateFileType(FilePathUtils::getName($req->path))) {
            throw ServiceException::of(ErrorCode::fileTypeNotAllowed());
        }
        $url = HttpUtils::removeUrlQuery($req->url);

        return $this->files->insert($this->conn, [
            'config_id' => $req->configId, 'name' => $req->name, 'path' => $req->path, 'url' => $url, 'type' => $type,
            'size' => $req->size,
        ], $operator);
    }

    /**
     * 下载（FileServiceImpl#getFileStream 与 FileController#getFileContent）：校验路径后读出该配置下的文件内容，不存在
     * 时返回 null；文件名取同一路径最新一条记录的原文件名，没有或为空时取路径的最后一段。内容整体读入内存（上传单个
     * 部件不超过 16 MiB）。
     *
     * @return array{0: string, 1: string}|null 文件名与内容
     */
    public function getFileContent(int $configId, string $path): ?array
    {
        FilePathUtils::validatePath($path);
        $stream = $this->configs->getFileClient($configId)->open($path);
        if ($stream === null) {
            return null;
        }
        try {
            $content = stream_get_contents($stream);
        } finally {
            fclose($stream);
        }
        if ($content === false) {
            throw new \RuntimeException('读取文件内容失败');
        }
        $file = $this->files->selectLatestByConfigIdAndPath($this->conn, $configId, $path);
        $filename = $file !== null && $file->name !== null && $file->name !== '' ? $file->name : FilePathUtils::getName($path);

        return [$filename, $content];
    }

    /**
     * FileServiceImpl#getFile：不存在时报「文件不存在」。
     */
    public function getFile(int $id): FileDO
    {
        return $this->validateFileExists($id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<FileDO>}
     */
    public function getFilePage(PageParam $page, ?string $path, ?string $type, array $createTime): array
    {
        return $this->files->selectPage($this->conn, $page, $path, $type, $createTime);
    }

    /**
     * FileServiceImpl#deleteFile：校验存在与路径（避免误删存储器里的其他文件），删除存储器里的内容与记录。
     */
    public function deleteFile(?int $operator, int $id): void
    {
        $file = $this->validateFileExists($id);
        $this->deleteFiles($operator, [$file], $this->contentClients([$file]), [$id]);
    }

    /**
     * FileServiceImpl#deleteFileList：先 selectByIds（空集合时 MyBatis 拼出 `IN ()` 报错，按系统异常；null 成员匹配
     * 不到行），删除存储器里的内容，再批量逻辑删除；不存在的编号忽略。
     */
    public function deleteFileList(?int $operator, LongList $ids): void
    {
        if ($ids->values === [] && !$ids->hasNull()) {
            throw new \RuntimeException('selectByIds 的编号集合为空（MyBatis 拼出 IN ()）');
        }
        $files = $ids->values === [] ? [] : $this->files->selectByIds($this->conn, $ids->values);
        $this->deleteFiles($operator, $files, $this->contentClients($files), $ids->values);
    }

    /**
     * 按顺序校验每个文件的路径与配置编号，取各自配置的存储器（同一配置只取一次）。记录没有配置编号时 Java 以 null
     * 取缓存的客户端，按系统异常。
     *
     * @param list<FileDO> $files
     * @return array<int, FileClient>
     */
    private function contentClients(array $files): array
    {
        $clients = [];
        foreach ($files as $file) {
            FilePathUtils::validatePath($file->path);
            if ($file->configId === null) {
                throw new \RuntimeException('文件记录 ' . $file->id . ' 没有配置编号');
            }
            $clients[$file->configId] ??= $this->configs->getFileClient($file->configId);
        }

        return $clients;
    }

    /**
     * @param list<FileDO> $files
     * @param array<int, FileClient> $clients
     * @param list<int> $ids
     */
    private function deleteFiles(?int $operator, array $files, array $clients, array $ids): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $files, $clients, $ids): void {
            $this->files->deleteByIds($conn, $ids, $operator);
            $external = [];
            foreach ($files as $file) {
                $client = $clients[(int) $file->configId];
                if ($client instanceof DbFileClient) {
                    $client->withConnection($conn)->delete($file->path);
                } else {
                    $external[] = [$client, $file->path];
                }
            }
            foreach ($external as [$client, $path]) {
                $client->delete($path);
            }
        });
    }

    private function validateFileExists(int $id): FileDO
    {
        return $this->files->selectById($this->conn, $id) ?? throw ServiceException::of(ErrorCode::fileNotExists());
    }

    /**
     * 写入内容并登记文件记录，返回存储器给出的访问 URL：DB 存储器的内容与记录在同一事务里插入；其它存储器先写入对象
     * 再登记，登记失败时补偿（见类注释）。
     *
     * @param array<string, mixed> $row
     */
    private function saveFile(?int $operator, FileClient $client, string $content, array $row): string
    {
        if ($client instanceof DbFileClient) {
            return Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $client, $content, $row): string {
                $row['url'] = $client->withConnection($conn)->upload($content, (string) $row['path'], (string) $row['type'], $operator);
                $this->files->insert($conn, $row, $operator);

                return $row['url'];
            });
        }
        $path = (string) $row['path'];
        $row['url'] = $client->upload($content, $path, (string) $row['type'], $operator);
        try {
            $this->files->insert($this->conn, $row, $operator);
        } catch (\Throwable $e) {
            $this->compensateUpload($client, $path);
            throw $e;
        }

        return $row['url'];
    }

    /**
     * 外置存储登记失败的补偿（php/AGENTS.md 第 9 节，同 Rust）：同一配置、同一路径没有在用的文件记录时删除刚写入的对象；
     * 有时保留（同一天同名上传覆盖的是共用的对象）。补偿失败只留下孤儿对象，不掩盖登记的错误。
     */
    private function compensateUpload(FileClient $client, string $path): void
    {
        try {
            if ($this->files->selectLatestByConfigIdAndPath($this->conn, $client->id(), $path) === null) {
                $client->delete($path);
            }
        } catch (\Throwable) {
            // 登记的错误照常抛出
        }
    }

    /**
     * FileServiceImpl#validateContentType：识别出的类型必须允许上传；文件名带扩展名时按扩展名识别的类型也必须允许上传，
     * 且图片与 .bin 的扩展名类型必须与内容类型一致。
     */
    private static function validateContentType(string $type, string $name): void
    {
        $nameType = FilePathUtils::extName($name) !== '' ? self::validateFileType($name) : null;
        if (!self::isAllowedFileType($type, $name)
            || ((FileTypes::isImage($nameType) || self::isAllowedBinaryFile($nameType, $name)) && $type !== $nameType)) {
            throw ServiceException::of(ErrorCode::fileTypeNotAllowed());
        }
    }

    /**
     * FileServiceImpl#validateFileType：只按文件名识别类型，必须允许上传。
     */
    private static function validateFileType(string $name): string
    {
        $type = FileTypes::detectByName($name);
        if (!self::isAllowedFileType($type, $name)) {
            throw ServiceException::of(ErrorCode::fileTypeNotAllowed());
        }

        return $type;
    }

    private static function isAllowedFileType(string $type, string $name): bool
    {
        return in_array($type, self::ALLOWED_FILE_TYPES, true) || self::isAllowedBinaryFile($type, $name);
    }

    /**
     * FileServiceImpl#isAllowedBinaryFile：类型是 application/octet-stream 且扩展名（不区分大小写）在白名单里。
     */
    private static function isAllowedBinaryFile(?string $type, string $name): bool
    {
        if ($type !== FileTypes::OCTET_STREAM) {
            return false;
        }
        $extension = FilePathUtils::extName($name);

        return $extension !== '' && in_array(mb_strtolower($extension, 'UTF-8'), self::ALLOWED_BINARY_EXTENSIONS, true);
    }

    /**
     * FileServiceImpl#appendExtension：文件名没有扩展名时，按类型补上 Tika 登记的第一个扩展名（取不到时不补）。
     */
    private static function appendExtension(string $name, string $type): string
    {
        return FilePathUtils::extName($name) !== '' ? $name : $name . FileTypes::extension($type);
    }

    /**
     * FileServiceImpl#generateUploadPath：`[目录/]yyyyMMdd/文件名`（日期按服务时区；基线不加时间戳后缀），同一天同名
     * 上传得到同一路径。
     */
    private function generateUploadPath(string $name, ?string $directory): string
    {
        FilePathUtils::validateFileName($name);
        FilePathUtils::validatePath($name);
        if (!FilePathUtils::isDirectoryValid($directory)) {
            throw ServiceException::of(ErrorCode::filePathInvalid());
        }
        $path = $this->config->now()->format('Ymd') . '/' . $name;

        return $directory === null || $directory === '' ? $path : $directory . '/' . $path;
    }
}
