// Bộ tạo mã QR tối giản theo ISO/IEC 18004, tự viết để không thêm thư viện (TD-35): chế độ chữ-số
// khi chuỗi chỉ gồm 0–9, A–Z, dấu cách và $%*+-./: (mã check-in đúng dạng này nên mã nhỏ), còn lại
// chế độ byte UTF-8; mức sửa lỗi M; phiên bản 1–10 (đủ cho chuỗi tới khoảng 200 ký tự chữ-số);
// mặt nạ chọn theo điểm phạt chuẩn. Trả ma trận ô tối (true) / sáng (false), chưa có lề.

export type QrMatrix = boolean[][];

const ALPHANUMERIC = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:";
const MAX_VERSION = 10;
// Mức M, phiên bản 1–10: số codeword sửa lỗi mỗi khối, số khối (bảng 9 của tiêu chuẩn)
const ECC_PER_BLOCK = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26];
const BLOCKS = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
const FORMAT_BITS_M = 0; // L = 1, M = 0, Q = 3, H = 2
const PENALTY = { run: 3, block: 3, finder: 40, balance: 10 };

class BitBuffer {
  readonly bits: number[] = [];
  push(value: number, length: number): void {
    for (let i = length - 1; i >= 0; i -= 1) this.bits.push((value >>> i) & 1);
  }
}

function rawDataModules(version: number): number {
  let result = (16 * version + 128) * version + 64;
  if (version >= 2) {
    const align = Math.floor(version / 7) + 2;
    result -= (25 * align - 10) * align - 55;
    if (version >= 7) result -= 36;
  }
  return result;
}

function dataCodewords(version: number): number {
  return (
    Math.floor(rawDataModules(version) / 8) - ECC_PER_BLOCK[version - 1]! * BLOCKS[version - 1]!
  );
}

// ---------------------------------------------------------------------------- Reed–Solomon
function gfMultiply(x: number, y: number): number {
  let z = 0;
  for (let i = 7; i >= 0; i -= 1) {
    z = (z << 1) ^ ((z >>> 7) * 0x11d);
    z ^= ((y >>> i) & 1) * x;
  }
  return z & 0xff;
}

function rsDivisor(degree: number): number[] {
  const result = new Array<number>(degree).fill(0);
  result[degree - 1] = 1;
  let root = 1;
  for (let i = 0; i < degree; i += 1) {
    for (let j = 0; j < degree; j += 1) {
      result[j] = gfMultiply(result[j]!, root);
      if (j + 1 < degree) result[j]! ^= result[j + 1]!;
    }
    root = gfMultiply(root, 0x02);
  }
  return result;
}

function rsRemainder(data: number[], divisor: number[]): number[] {
  const result = new Array<number>(divisor.length).fill(0);
  for (const byte of data) {
    const factor = byte ^ result.shift()!;
    result.push(0);
    divisor.forEach((coef, i) => {
      result[i]! ^= gfMultiply(coef, factor);
    });
  }
  return result;
}

function withEcc(data: number[], version: number): number[] {
  const blocks = BLOCKS[version - 1]!;
  const eccLength = ECC_PER_BLOCK[version - 1]!;
  const raw = Math.floor(rawDataModules(version) / 8);
  const shortBlocks = blocks - (raw % blocks);
  const shortLength = Math.floor(raw / blocks);
  const divisor = rsDivisor(eccLength);
  const parts: number[][] = [];
  let offset = 0;
  for (let i = 0; i < blocks; i += 1) {
    const size = shortLength - eccLength + (i < shortBlocks ? 0 : 1);
    const block = data.slice(offset, offset + size);
    offset += size;
    const ecc = rsRemainder(block, divisor);
    if (i < shortBlocks) block.push(0); // chỗ trống để các khối dài bằng nhau khi xen kẽ
    parts.push([...block, ...ecc]);
  }
  const result: number[] = [];
  for (let i = 0; i < parts[0]!.length; i += 1) {
    parts.forEach((part, j) => {
      if (i !== shortLength - eccLength || j >= shortBlocks) result.push(part[i]!);
    });
  }
  return result;
}

// ---------------------------------------------------------------------------- dữ liệu
function encodeData(text: string): { version: number; codewords: number[] } {
  const alphanumeric = [...text].every((ch) => ALPHANUMERIC.includes(ch));
  const bytes = alphanumeric ? [] : [...new TextEncoder().encode(text)];
  const length = alphanumeric ? text.length : bytes.length;
  for (let version = 1; version <= MAX_VERSION; version += 1) {
    const countBits = alphanumeric ? (version <= 9 ? 9 : 11) : version <= 9 ? 8 : 16;
    const dataBits = alphanumeric ? 11 * Math.floor(length / 2) + 6 * (length % 2) : 8 * length;
    const capacity = dataCodewords(version) * 8;
    if (4 + countBits + dataBits > capacity) continue;
    const buffer = new BitBuffer();
    buffer.push(alphanumeric ? 0b0010 : 0b0100, 4);
    buffer.push(length, countBits);
    if (alphanumeric) {
      for (let i = 0; i + 1 < text.length; i += 2) {
        buffer.push(ALPHANUMERIC.indexOf(text[i]!) * 45 + ALPHANUMERIC.indexOf(text[i + 1]!), 11);
      }
      if (text.length % 2) buffer.push(ALPHANUMERIC.indexOf(text.at(-1)!), 6);
    } else {
      for (const byte of bytes) buffer.push(byte, 8);
    }
    buffer.push(0, Math.min(4, capacity - buffer.bits.length));
    buffer.push(0, (8 - (buffer.bits.length % 8)) % 8);
    const codewords: number[] = [];
    for (let i = 0; i < buffer.bits.length; i += 8) {
      codewords.push(buffer.bits.slice(i, i + 8).reduce((acc, bit) => (acc << 1) | bit, 0));
    }
    for (let pad = 0xec; codewords.length < capacity / 8; pad ^= 0xec ^ 0x11) codewords.push(pad);
    return { version, codewords };
  }
  throw new RangeError("Chuỗi quá dài cho mã QR phiên bản 10.");
}

// ---------------------------------------------------------------------------- ma trận
class Grid {
  readonly size: number;
  readonly dark: boolean[][];
  readonly fixed: boolean[][];

  constructor(readonly version: number) {
    this.size = version * 4 + 17;
    this.dark = Array.from({ length: this.size }, () => new Array<boolean>(this.size).fill(false));
    this.fixed = Array.from({ length: this.size }, () => new Array<boolean>(this.size).fill(false));
  }

  set(x: number, y: number, dark: boolean): void {
    this.dark[y]![x] = dark;
    this.fixed[y]![x] = true;
  }

  drawFunctionPatterns(): void {
    for (let i = 0; i < this.size; i += 1) {
      this.set(6, i, i % 2 === 0);
      this.set(i, 6, i % 2 === 0);
    }
    this.finder(3, 3);
    this.finder(this.size - 4, 3);
    this.finder(3, this.size - 4);
    const positions = this.alignmentPositions();
    const last = positions.length - 1;
    positions.forEach((x, i) =>
      positions.forEach((y, j) => {
        const nearFinder =
          (i === 0 && j === 0) || (i === 0 && j === last) || (i === last && j === 0);
        if (!nearFinder) this.alignment(x, y);
      }),
    );
    this.drawFormat(0); // giữ chỗ, ghi lại sau khi chọn mặt nạ
    this.drawVersion();
  }

  private finder(cx: number, cy: number): void {
    for (let dy = -4; dy <= 4; dy += 1) {
      for (let dx = -4; dx <= 4; dx += 1) {
        const x = cx + dx;
        const y = cy + dy;
        const distance = Math.max(Math.abs(dx), Math.abs(dy));
        if (x >= 0 && x < this.size && y >= 0 && y < this.size) {
          this.set(x, y, distance !== 2 && distance !== 4);
        }
      }
    }
  }

  private alignment(cx: number, cy: number): void {
    for (let dy = -2; dy <= 2; dy += 1) {
      for (let dx = -2; dx <= 2; dx += 1) {
        this.set(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
      }
    }
  }

  private alignmentPositions(): number[] {
    if (this.version === 1) return [];
    const count = Math.floor(this.version / 7) + 2;
    const step = Math.ceil((this.version * 4 + 4) / (count * 2 - 2)) * 2;
    const result = [6];
    for (let pos = this.size - 7; result.length < count; pos -= step) result.splice(1, 0, pos);
    return result;
  }

  drawFormat(mask: number): void {
    const data = (FORMAT_BITS_M << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i += 1) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const bits = ((data << 10) | rem) ^ 0x5412;
    const bit = (i: number) => ((bits >>> i) & 1) === 1;
    for (let i = 0; i <= 5; i += 1) this.set(8, i, bit(i));
    this.set(8, 7, bit(6));
    this.set(8, 8, bit(7));
    this.set(7, 8, bit(8));
    for (let i = 9; i < 15; i += 1) this.set(14 - i, 8, bit(i));
    for (let i = 0; i < 8; i += 1) this.set(this.size - 1 - i, 8, bit(i));
    for (let i = 8; i < 15; i += 1) this.set(8, this.size - 15 + i, bit(i));
    this.set(8, this.size - 8, true); // ô tối cố định
  }

  private drawVersion(): void {
    if (this.version < 7) return;
    let rem = this.version;
    for (let i = 0; i < 12; i += 1) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    const bits = (this.version << 12) | rem;
    for (let i = 0; i < 18; i += 1) {
      const dark = ((bits >>> i) & 1) === 1;
      const a = this.size - 11 + (i % 3);
      const b = Math.floor(i / 3);
      this.set(a, b, dark);
      this.set(b, a, dark);
    }
  }

  drawCodewords(codewords: number[]): void {
    let index = 0;
    const total = codewords.length * 8;
    for (let right = this.size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5; // bỏ qua cột định thời
      for (let vertical = 0; vertical < this.size; vertical += 1) {
        for (let j = 0; j < 2; j += 1) {
          const x = right - j;
          const upward = ((right + 1) & 2) === 0;
          const y = upward ? this.size - 1 - vertical : vertical;
          if (!this.fixed[y]![x] && index < total) {
            this.dark[y]![x] = ((codewords[index >>> 3]! >>> (7 - (index & 7))) & 1) === 1;
            index += 1;
          }
        }
      }
    }
  }

  applyMask(mask: number): void {
    for (let y = 0; y < this.size; y += 1) {
      for (let x = 0; x < this.size; x += 1) {
        if (this.fixed[y]![x]) continue;
        let invert: boolean;
        switch (mask) {
          case 0:
            invert = (x + y) % 2 === 0;
            break;
          case 1:
            invert = y % 2 === 0;
            break;
          case 2:
            invert = x % 3 === 0;
            break;
          case 3:
            invert = (x + y) % 3 === 0;
            break;
          case 4:
            invert = (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
            break;
          case 5:
            invert = ((x * y) % 2) + ((x * y) % 3) === 0;
            break;
          case 6:
            invert = (((x * y) % 2) + ((x * y) % 3)) % 2 === 0;
            break;
          default:
            invert = (((x + y) % 2) + ((x * y) % 3)) % 2 === 0;
        }
        if (invert) this.dark[y]![x] = !this.dark[y]![x];
      }
    }
  }

  penalty(): number {
    let result = 0;
    const size = this.size;
    const at = (x: number, y: number, rows: boolean) =>
      rows ? this.dark[y]![x]! : this.dark[x]![y]!;
    for (const rows of [true, false]) {
      for (let line = 0; line < size; line += 1) {
        let color = false;
        let run = 0;
        const history = [0, 0, 0, 0, 0, 0, 0];
        for (let pos = 0; pos < size; pos += 1) {
          if (at(pos, line, rows) === color) {
            run += 1;
            if (run === 5) result += PENALTY.run;
            else if (run > 5) result += 1;
          } else {
            addHistory(run, history, size);
            if (!color) result += finderPatterns(history) * PENALTY.finder;
            color = at(pos, line, rows);
            run = 1;
          }
        }
        if (color) {
          addHistory(run, history, size);
          run = 0;
        }
        addHistory(run + size, history, size);
        result += finderPatterns(history) * PENALTY.finder;
      }
    }
    for (let y = 0; y < size - 1; y += 1) {
      for (let x = 0; x < size - 1; x += 1) {
        const color = this.dark[y]![x];
        if (
          color === this.dark[y]![x + 1] &&
          color === this.dark[y + 1]![x] &&
          color === this.dark[y + 1]![x + 1]
        ) {
          result += PENALTY.block;
        }
      }
    }
    const dark = this.dark.reduce((sum, row) => sum + row.filter(Boolean).length, 0);
    const total = size * size;
    const k = Math.ceil(Math.abs(dark * 20 - total * 10) / total) - 1;
    return result + k * PENALTY.balance;
  }
}

/** Lịch sử độ dài các đoạn liền màu (mới nhất ở đầu); đoạn đầu dòng tính thêm lề sáng. */
function addHistory(run: number, history: number[], size: number): void {
  history.pop();
  history.unshift(history[0] === 0 ? run + size : run);
}

/** Số mẫu 1:1:3:1:1 giống ô định vị, có ít nhất 4 ô sáng ở một bên. */
function finderPatterns(history: number[]): number {
  const [h0, n, h2, h3, h4, h5, h6] = history as [
    number,
    number,
    number,
    number,
    number,
    number,
    number,
  ];
  const core = n > 0 && h2 === n && h3 === n * 3 && h4 === n && h5 === n;
  return (core && h0 >= n * 4 && h6 >= n ? 1 : 0) + (core && h6 >= n * 4 && h0 >= n ? 1 : 0);
}

export function encodeQr(text: string): QrMatrix {
  const { version, codewords } = encodeData(text);
  const grid = new Grid(version);
  grid.drawFunctionPatterns();
  grid.drawCodewords(withEcc(codewords, version));
  let best = 0;
  let bestScore = Number.POSITIVE_INFINITY;
  for (let mask = 0; mask < 8; mask += 1) {
    grid.applyMask(mask);
    grid.drawFormat(mask);
    const score = grid.penalty();
    if (score < bestScore) {
      best = mask;
      bestScore = score;
    }
    grid.applyMask(mask); // XOR lần nữa để bỏ mặt nạ
  }
  grid.applyMask(best);
  grid.drawFormat(best);
  return grid.dark;
}
