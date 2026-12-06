/**
 * 读取 TrueType/OpenType 字体的 cmap（格式 4、12），判断字符是否有字形。只用于启动时检查水印文字，
 * 不参与绘制。
 */

export function readCoveredCodePoints(font: Buffer): Set<number> {
  const covered = new Set<number>();
  const numTables = font.readUInt16BE(4);
  let cmapOffset = -1;
  for (let i = 0; i < numTables; i++) {
    const record = 12 + i * 16;
    if (font.toString('latin1', record, record + 4) === 'cmap') {
      cmapOffset = font.readUInt32BE(record + 8);
    }
  }
  if (cmapOffset < 0) {
    return covered;
  }
  const subtables = font.readUInt16BE(cmapOffset + 2);
  for (let i = 0; i < subtables; i++) {
    const offset = cmapOffset + font.readUInt32BE(cmapOffset + 4 + i * 8 + 4);
    const format = font.readUInt16BE(offset);
    if (format === 4) {
      readFormat4(font, offset, covered);
    } else if (format === 12) {
      readFormat12(font, offset, covered);
    }
  }
  return covered;
}

function readFormat4(font: Buffer, offset: number, covered: Set<number>): void {
  const segCount = font.readUInt16BE(offset + 6) / 2;
  const endCodes = offset + 14;
  const startCodes = endCodes + segCount * 2 + 2;
  const idDeltas = startCodes + segCount * 2;
  const idRangeOffsets = idDeltas + segCount * 2;
  for (let s = 0; s < segCount; s++) {
    const end = font.readUInt16BE(endCodes + s * 2);
    const start = font.readUInt16BE(startCodes + s * 2);
    const delta = font.readInt16BE(idDeltas + s * 2);
    const rangeOffset = font.readUInt16BE(idRangeOffsets + s * 2);
    for (let code = start; code <= end && code !== 0xffff; code++) {
      let glyph: number;
      if (rangeOffset === 0) {
        glyph = (code + delta) & 0xffff;
      } else {
        const glyphAddress = idRangeOffsets + s * 2 + rangeOffset + (code - start) * 2;
        glyph = font.readUInt16BE(glyphAddress);
        if (glyph !== 0) {
          glyph = (glyph + delta) & 0xffff;
        }
      }
      if (glyph !== 0) {
        covered.add(code);
      }
    }
  }
}

function readFormat12(font: Buffer, offset: number, covered: Set<number>): void {
  const groups = font.readUInt32BE(offset + 12);
  for (let g = 0; g < groups; g++) {
    const base = offset + 16 + g * 12;
    const start = font.readUInt32BE(base);
    const end = font.readUInt32BE(base + 4);
    const startGlyph = font.readUInt32BE(base + 8);
    for (let code = start; code <= end; code++) {
      if (startGlyph + (code - start) !== 0) {
        covered.add(code);
      }
    }
  }
}

/** 文本里字体缺字形的字符（空格不算）。 */
export function missingGlyphs(covered: Set<number>, text: string): string[] {
  const missing: string[] = [];
  for (const char of text) {
    const codePoint = char.codePointAt(0) ?? 0;
    if (char !== ' ' && !covered.has(codePoint)) {
      missing.push(char);
    }
  }
  return missing;
}
