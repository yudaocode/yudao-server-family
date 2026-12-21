namespace Yudao.Framework.Mq;

/// <summary>
/// 进程内事件。装配时指定业务消费者，发布时在当前线程按订阅顺序通知，异步执行由消费者负责。
/// </summary>
public sealed class LocalEvent<T>(Action<T> consumer)
{
    public event Action<T> Published = consumer;

    public void Publish(T message) => Published(message);
}
