/** ali-ons 未附类型声明，仅列本项目使用的广播和发送接口。 */
declare module 'ali-ons' {
  class Client {
    constructor(options: Record<string, unknown>);
    ready(): Promise<void>;
    close(): Promise<void>;
    on(event: 'error', handler: (err: Error) => void): void;
  }
  export class Message {
    constructor(topic: string, body: Buffer);
    body: Buffer;
    properties: Record<string, string>;
  }
  export class Consumer extends Client {
    readonly processQueueTable: ReadonlyMap<string, unknown>;
    subscribe(topic: string, filter: string, handler: (msg: Message) => Promise<void>): void;
  }
  export class Producer extends Client {
    send(message: Message): Promise<unknown>;
  }
}
