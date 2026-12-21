//! 进程内异步事件，对应 Spring 的 publishEvent 和带 @Async 的 @EventListener。

use std::sync::Arc;

use futures_util::future::BoxFuture;
use tokio::sync::watch;

type Listener<T> = Arc<dyn Fn(Arc<T>) -> BoxFuture<'static, ()> + Send + Sync>;

/// 每种消息在装配时注册监听器，发布时共享只读消息，每个监听器独立执行。
pub struct LocalEvent<T> {
    listeners: Vec<Listener<T>>,
    active: watch::Sender<()>,
}

impl<T> Default for LocalEvent<T> {
    fn default() -> Self {
        Self {
            listeners: Vec::new(),
            active: watch::channel(()).0,
        }
    }
}

impl<T: Send + Sync + 'static> LocalEvent<T> {
    pub fn subscribe<F>(&mut self, listener: impl Fn(Arc<T>) -> F + Send + Sync + 'static)
    where
        F: Future<Output = ()> + Send + 'static,
    {
        self.listeners
            .push(Arc::new(move |message| Box::pin(listener(message))));
    }

    pub fn publish(&self, message: T) {
        let message = Arc::new(message);
        for listener in &self.listeners {
            let listener = listener.clone();
            let message = message.clone();
            // 每个任务持有一个接收端，正常完成、取消或 panic 都会释放。
            let active = self.active.subscribe();
            tokio::spawn(async move {
                let _active = active;
                listener(message).await;
            });
        }
    }

    /// 停止接收请求后等待在途监听器结束。
    pub async fn wait(&self) {
        self.active.closed().await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::sync::{Notify, mpsc};

    #[tokio::test]
    async fn publish_fans_out_and_wait_drains_each_batch() {
        let mut events = LocalEvent::<i32>::default();
        let (sender, mut receiver) = mpsc::unbounded_channel();
        let gate = Arc::new(Notify::new());
        for n in [1, 2] {
            let gate = gate.clone();
            let sender = sender.clone();
            events.subscribe(move |value| {
                let gate = gate.clone();
                let sender = sender.clone();
                async move {
                    if n == 2 {
                        gate.notified().await;
                    }
                    sender.send(*value + n).unwrap();
                }
            });
        }
        for value in [10, 20] {
            events.publish(value);
            assert_eq!(receiver.recv().await, Some(value + 1));
            assert!(futures_util::FutureExt::now_or_never(events.wait()).is_none());
            gate.notify_one();
            events.wait().await;
            assert_eq!(receiver.try_recv(), Ok(value + 2));
        }
    }
}
