import { describe, expect, it } from "vitest";

import { encodeQr } from "./qr";

const draw = (matrix: boolean[][]) => matrix.map((row) => row.map((v) => (v ? "#" : ".")).join(""));

// Đã đối chiếu từng ô với bộ tạo QR tham chiếu (qrcodegen của Nayuki, mức M) lúc viết.
const GOLDEN = [
  "#######...###.#######",
  "#.....#.......#.....#",
  "#.###.#.###.#.#.###.#",
  "#.###.#.#.##..#.###.#",
  "#.###.#.#.###.#.###.#",
  "#.....#.#...#.#.....#",
  "#######.#.#.#.#######",
  "........#.###........",
  "#.#####...#.#.#####..",
  "...###..###.#.##.#..#",
  ".##...######...#.....",
  "##...........######..",
  ".##.###.####....#..##",
  "........#####...##.##",
  "#######..#..#####....",
  "#.....#.#..##.#..####",
  "#.###.#.###.#####.##.",
  "#.###.#.###.####..#..",
  "#.###.#.#..#...#.#...",
  "#.....#........#.#..#",
  "#######.##.#...#..#..",
];

describe("encodeQr", () => {
  it("mã lịch hẹn ngắn ra đúng ma trận phiên bản 1", () => {
    expect(draw(encodeQr("LH-261019-1P5E"))).toEqual(GOLDEN);
  });

  it("mã check-in chữ-số khoảng 45 ký tự vừa phiên bản 3 (29 × 29)", () => {
    const matrix = encodeQr("C1.4120.20261017.ABCDEFGHIJKLMNOPQRSTUVWXYZ");
    expect(matrix).toHaveLength(29);
    expect(matrix.every((row) => row.length === 29)).toBe(true);
  });

  it("chuỗi có dấu dùng chế độ byte UTF-8, phiên bản lớn dần theo độ dài", () => {
    expect(encodeQr("Phòng khám")).toHaveLength(21);
    expect(encodeQr("Đặt lịch khám bệnh tích hợp trợ lý AI. ".repeat(4))).toHaveLength(57);
  });

  it("ba ô định vị và vạch định thời nằm đúng chỗ", () => {
    const matrix = encodeQr("C1.7.20261027.Q6Q2ZJ5W3ZK7MVYQ5B2ZPJXJ6E");
    const size = matrix.length;
    const finder = ["#######", "#.....#", "#.###.#", "#.###.#", "#.###.#", "#.....#", "#######"];
    const corner = (x0: number, y0: number) =>
      finder.map((_, dy) =>
        Array.from({ length: 7 }, (_, dx) => (matrix[y0 + dy]![x0 + dx] ? "#" : ".")).join(""),
      );
    expect(corner(0, 0)).toEqual(finder);
    expect(corner(size - 7, 0)).toEqual(finder);
    expect(corner(0, size - 7)).toEqual(finder);
    for (let i = 8; i < size - 8; i += 1) {
      expect(matrix[6]![i]).toBe(i % 2 === 0);
      expect(matrix[i]![6]).toBe(i % 2 === 0);
    }
  });

  it("chuỗi quá dài báo lỗi thay vì vẽ mã sai", () => {
    expect(() => encodeQr("x".repeat(400))).toThrow(RangeError);
  });
});
