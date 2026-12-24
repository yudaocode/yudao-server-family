<?php

declare(strict_types=1);

namespace app\command;

use app\framework\config\LoggerFactory;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\security\SecurityBackend;
use app\framework\websocket\message_bus\channel\PushMessage;
use app\framework\websocket\message_bus\PushBus;
use app\framework\websocket\workerman\PushGateway;
use app\infra\websocket\DemoWebSocketMessageListener;
use Channel\Client as ChannelClient;
use Channel\Server as ChannelServer;
use Psr\Log\LoggerInterface;
use think\console\Command;
use think\console\Input;
use think\console\Output;
use think\db\ConnectionInterface;
use Workerman\Connection\TcpConnection;
use Workerman\Worker;

/**
 * Workerman 推送网关：`php think yudao:gateway`，前台运行（容器的主进程）。
 *
 * 默认一个 Workerman 主进程下两个子进程：Channel 服务（YUDAO_CHANNEL_LISTEN_HOST:YUDAO_CHANNEL_PORT，只在内部网络监听，
 * FPM 经它把推送交给网关）与网关 Worker（YUDAO_GATEWAY_LISTEN，承载 /infra/ws、/infra/sse/connect、/infra/sse/close，
 * 由同源代理转入）。网关 Worker 只起一个进程，本机会话都在这个进程里。数据库、Redis 连接在子进程里按需建立，
 * 数据库连接断开后由 ThinkORM 重连。跨实例发送器按协议增加发布与订阅 Worker。
 */
final class GatewayCommand extends Command
{
    protected function configure(): void
    {
        $this->setName('yudao:gateway')->setDescription('启动 WebSocket / SSE 推送网关与 Channel 服务');
    }

    protected function execute(Input $input, Output $output): int
    {
        $config = $this->app->make(YudaoConfig::class);
        assert($config instanceof YudaoConfig);
        $logger = LoggerFactory::create('gateway', $config->logLevel);
        $this->app->instance(LoggerInterface::class, $logger);
        $this->app->bind(ConnectionInterface::class, static fn(YudaoConfig $c): ConnectionInterface => ConnectionFactory::connect($c, true));

        $runtime = sys_get_temp_dir() . DIRECTORY_SEPARATOR;
        Worker::$pidFile = $runtime . 'yudao-gateway.pid';
        Worker::$logFile = $runtime . 'yudao-gateway-workerman.log';

        new ChannelServer($config->channelListenHost, $config->channelPort);

        $buses = PushBus::enabled($config->webSocketEnable, $config->sseEnable);
        foreach ($buses as $bus) {
            $bus->start($config, $logger);
        }
        $worker = new Worker('tcp://' . $config->gatewayListen);
        $worker->name = 'PushGateway';
        $worker->count = 1;
        $gateway = null;
        $worker->onWorkerStart = function (Worker $worker) use ($config, $logger, $buses, &$gateway): void {
            $backend = $this->app->make(SecurityBackend::class);
            assert($backend instanceof SecurityBackend);
            $gateway = new PushGateway(
                $backend,
                $logger,
                $config->sseEnable,
                $config->sseHeartbeatIntervalMillis,
                $config->pushRecheckIntervalMillis,
                [new DemoWebSocketMessageListener()],
                isset($buses['websocket']),
                $config->webSocketEnable,
            );
            $worker->onConnect = [$gateway, 'onConnect'];
            $worker->onMessage = static function (TcpConnection $connection, mixed $data) use ($gateway): void {
                $gateway->onMessage($connection, is_string($data) ? $data : '');
            };
            $worker->onClose = [$gateway, 'onClose'];
            $worker->onBufferFull = [$gateway, 'onBufferFull'];
            $channelHost = $config->channelListenHost === '0.0.0.0' ? '127.0.0.1' : $config->channelListenHost;
            ChannelClient::connect($channelHost, $config->channelPort);
            // workerman/channel 的注释把参数类型写成了不存在的 callback 类
            ChannelClient::on(PushMessage::CHANNEL, static function (mixed $json) use ($buses, $gateway): void { // @phpstan-ignore argument.type
                // 启用总线的协议由发布进程处理，其余（含格式不对、要记日志的）交给网关
                $message = $buses === [] ? null : PushMessage::fromJson($json);
                if ($message === null || !isset($buses[$message->transport])) {
                    $gateway->deliver($json);
                }
            });
            ChannelClient::on(PushBus::DELIVERY, [$gateway, 'deliver']); // @phpstan-ignore argument.type
            $gateway->startTimers();
            $logger->info('推送网关已启动', [
                'listen' => $config->gatewayListen,
                'webSocketEnabled' => $config->webSocketEnable,
                'sseEnabled' => $config->sseEnable,
                'heartbeatMillis' => $config->sseHeartbeatIntervalMillis,
                'recheckMillis' => $config->pushRecheckIntervalMillis,
            ]);
        };
        $worker->onWorkerStop = static function () use (&$gateway): void {
            if ($gateway instanceof PushGateway) {
                $gateway->shutdown();
            }
        };

        // Workerman 从全局 $argv 读取启动命令；think 的命令行参数不能交给它
        $GLOBALS['argv'] = [$GLOBALS['argv'][0] ?? 'think', 'start'];
        Worker::runAll();

        return 0;
    }
}
