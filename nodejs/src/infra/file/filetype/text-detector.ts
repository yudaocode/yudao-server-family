/** 对应 Tika 的 TextStatistics：统计各字节出现次数，判断像不像 ASCII 或 UTF-8 文本。 */
class TextStatistics {
  private readonly counts = new Array<number>(256).fill(0);
  private total = 0;

  addData(buf: Uint8Array): void {
    for (const b of buf) {
      this.counts[b]++;
      this.total++;
    }
  }

  private count(from: number, to: number): number {
    let n = 0;
    for (let i = from; i < to; i++) n += this.counts[i];
    return n;
  }

  /** 统计允许出现在文本里的控制字符：制表、换行、回车、换页、ESC。 */
  private countSafeControl(): number {
    return this.counts[0x09] + this.counts[0x0a] + this.counts[0x0d] + this.counts[0x0c] + this.counts[0x1b];
  }

  /** 对应 isMostlyAscii：不安全的控制字符少于 2%，可打印 ASCII 加安全控制字符超过 90%。 */
  isMostlyAscii(): boolean {
    const control = this.count(0, 0x20);
    const ascii = this.count(0x20, 128);
    const safe = this.countSafeControl();
    return this.total > 0 && (control - safe) * 100 < this.total * 2 && (ascii + safe) * 100 > this.total * 90;
  }

  /** 对应 looksLikeUTF8：UTF-8 起始字节与续字节数量大致对应，且没有 0xF8 以上的字节。 */
  looksLikeUtf8(): boolean {
    const control = this.count(0, 0x20);
    let utf8 = this.count(0x20, 0x80);
    const safe = this.countSafeControl();
    let expectedContinuation = 0;
    const leading = [this.count(0xc0, 0xe0), this.count(0xe0, 0xf0), this.count(0xf0, 0xf8)];
    leading.forEach((l, i) => {
      utf8 += l;
      expectedContinuation += (i + 1) * l;
    });
    const continuation = this.count(0x80, 0xc0);
    return (
      utf8 > 0 &&
      continuation <= expectedContinuation &&
      continuation >= expectedContinuation - 3 &&
      this.count(0xf8, 0x100) === 0 &&
      (control - safe) * 100 < utf8 * 2
    );
  }
}

/**
 * 对应 TextDetector.detect：没有任何 magic 命中时的兜底，只看开头 bytesToTest 个字节，
 * 像文本返回 true（text/plain），否则 false（application/octet-stream）。
 */
export function detectText(data: Uint8Array, bytesToTest: number): boolean {
  const head = data.length > bytesToTest ? data.subarray(0, bytesToTest) : data;
  const stats = new TextStatistics();
  stats.addData(head);
  return stats.isMostlyAscii() || stats.looksLikeUtf8();
}
