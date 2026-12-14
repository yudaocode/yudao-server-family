<?php

declare(strict_types=1);

/*
 * SmtpSenderTest 用的最小 SMTP 服务端（同 Go smtp_test.go 的 fakeServer）：只绑 127.0.0.1 随机端口，逐个处理连接，按场景
 * 应答并把收到的命令、邮件与认证写进日志文件（每条命令先记录再应答，客户端收到应答时日志已包含该命令）。
 *
 * 用法：php fake_smtp.php <配置 JSON 文件>。配置：portFile、logFile、implicit（隐式 TLS）、ehlo（扩展行）、reject（命令 →
 * 应答）、stall（收到该前缀的命令后 2 秒不应答再断开）、plainChallenge（AUTH PLAIN 再回 334，之后 535）、cert（证书与私钥的
 * PEM 文件）。
 */

$config = json_decode((string) file_get_contents($argv[1]), true, 512, JSON_THROW_ON_ERROR);
$context = stream_context_create(['ssl' => ['local_cert' => $config['cert'] ?? '', 'verify_peer' => false]]);
$server = stream_socket_server('tcp://127.0.0.1:0', $errno, $error, STREAM_SERVER_BIND | STREAM_SERVER_LISTEN, $context);
if ($server === false) {
    fwrite(STDERR, $error . "\n");
    exit(1);
}
$name = (string) stream_socket_get_name($server, false);
file_put_contents($config['portFile'] . '.tmp', substr($name, (int) strrpos($name, ':') + 1));
rename($config['portFile'] . '.tmp', $config['portFile']);

$log = ['commands' => [], 'data' => '', 'user' => '', 'pass' => '', 'tls' => false];
$save = static function () use (&$log, $config): void {
    file_put_contents($config['logFile'] . '.tmp', json_encode($log, JSON_THROW_ON_ERROR));
    rename($config['logFile'] . '.tmp', $config['logFile']);
};
$save();

while (is_resource($server)) {
    $conn = @stream_socket_accept($server, -1);
    if ($conn === false) {
        continue;
    }
    handle($conn, $config, $log, $save);
    if (is_resource($conn)) {
        fclose($conn);
    }
}

/**
 * @param resource $conn
 * @param array<string, mixed> $config
 * @param array<string, mixed> $log
 */
function handle($conn, array $config, array &$log, Closure $save): void
{
    stream_set_timeout($conn, 30);
    $ehlo = $config['ehlo'] ?? ['AUTH LOGIN PLAIN'];
    $reject = $config['reject'] ?? [];
    $stall = $config['stall'] ?? '';
    $write = static function (string $line) use ($conn): void {
        @fwrite($conn, $line . "\r\n");
    };
    if (($config['implicit'] ?? false) === true) {
        if (@stream_socket_enable_crypto($conn, true, STREAM_CRYPTO_METHOD_TLS_SERVER) !== true) {
            return;
        }
        $log['tls'] = true;
        $save();
    }
    $write('220 fake ESMTP');
    while (true) {
        $line = fgets($conn);
        if ($line === false) {
            return;
        }
        $line = rtrim($line, "\r\n");
        $log['commands'][] = $line;
        $save();
        $verb = strtoupper(explode(' ', $line, 2)[0]);
        if ($stall !== '' && str_starts_with(strtoupper($line), $stall)) {
            sleep(2);

            return;
        }
        if (isset($reject[$verb])) {
            $write($reject[$verb]);

            continue;
        }
        switch ($verb) {
            case 'EHLO':
                $lines = ['fake', ...$ehlo];
                foreach ($lines as $i => $item) {
                    $write('250' . ($i === count($lines) - 1 ? ' ' : '-') . $item);
                }
                break;
            case 'STARTTLS':
                $write('220 ready');
                if (@stream_socket_enable_crypto($conn, true, STREAM_CRYPTO_METHOD_TLS_SERVER) !== true) {
                    return;
                }
                $log['tls'] = true;
                $save();
                $ehlo = array_values(array_filter($ehlo, static fn(string $item): bool => strcasecmp($item, 'STARTTLS') !== 0));
                break;
            case 'AUTH':
                $fields = preg_split('/\s+/', $line, -1, PREG_SPLIT_NO_EMPTY) ?: [];
                if (strtoupper($fields[1] ?? '') === 'PLAIN') {
                    if (($config['plainChallenge'] ?? false) === true) {
                        $write('334 bW9yZQ==');
                        $reply = fgets($conn);
                        if ($reply !== false) {
                            $log['commands'][] = rtrim($reply, "\r\n");
                            $save();
                        }
                        $write('535 rejected');

                        continue 2;
                    }
                    $parts = explode("\0", (string) base64_decode($fields[2] ?? '', true));
                    $log['user'] = $parts[1] ?? '';
                    $log['pass'] = $parts[2] ?? '';
                } else {
                    $write('334 VXNlcm5hbWU6');
                    $user = (string) fgets($conn);
                    $write('334 UGFzc3dvcmQ6');
                    $pass = (string) fgets($conn);
                    $log['user'] = (string) base64_decode(trim($user), true);
                    $log['pass'] = (string) base64_decode(trim($pass), true);
                }
                $save();
                $write('235 ok');
                break;
            case 'MAIL':
            case 'RCPT':
            case 'RSET':
            case 'NOOP':
                $write('250 ok');
                break;
            case 'DATA':
                $write('354 go');
                $data = '';
                while (true) {
                    $chunk = fgets($conn);
                    if ($chunk === false) {
                        return;
                    }
                    if ($chunk === ".\r\n") {
                        break;
                    }
                    $data .= $chunk;
                }
                $log['data'] = $data;
                $save();
                $write('250 queued');
                break;
            case 'QUIT':
                $write('221 bye');

                return;
            default:
                $write('502 unknown');
        }
    }
}
