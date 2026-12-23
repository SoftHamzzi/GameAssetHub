/* A QR code drawn here, so the address never leaves this computer.
   Byte mode, error correction M, versions 1 to 10: up to 213 bytes, far more than an address needs. */
const qrCode = (() => {
  const correction = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26], blocks = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
  const codewords = [26, 44, 70, 100, 134, 172, 196, 242, 292, 346];
  const centers = [[], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];
  const masks = [(x, y) => (x + y) % 2, (x, y) => y % 2, x => x % 3, (x, y) => (x + y) % 3, (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2,
    (x, y) => x * y % 2 + x * y % 3, (x, y) => (x * y % 2 + x * y % 3) % 2, (x, y) => ((x + y) % 2 + x * y % 3) % 2];

  function times(a, b) {
    let result = 0;
    for (let bit = 7; bit >= 0; bit--) result = (result << 1) ^ ((result >> 7) * 0x11d) ^ ((b >> bit & 1) * a);
    return result;
  }
  function remainder(data, degree) {
    let divisor = [...Array(degree - 1).fill(0), 1], root = 1;
    for (let index = 0; index < degree; index++, root = times(root, 2)) divisor = divisor.map((value, at) => times(value, root) ^ (divisor[at + 1] || 0));
    const rest = Array(degree).fill(0);
    for (const byte of data) {
      const factor = byte ^ rest.shift();
      rest.push(0);
      divisor.forEach((value, at) => { rest[at] ^= times(value, factor); });
    }
    return rest;
  }
  function encode(bytes, version) {
    const room = codewords[version - 1] - correction[version - 1] * blocks[version - 1];
    const bits = [];
    const put = (value, length) => { for (let at = length - 1; at >= 0; at--) bits.push(value >> at & 1); };
    put(4, 4);
    put(bytes.length, version < 10 ? 8 : 16);
    for (const byte of bytes) put(byte, 8);
    put(0, Math.min(4, room * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    const data = [];
    for (let at = 0; at < bits.length; at += 8) data.push(Number.parseInt(bits.slice(at, at + 8).join(''), 2));
    for (let pad = 0xec; data.length < room; pad ^= 0xec ^ 0x11) data.push(pad);

    const many = blocks[version - 1], short = Math.floor(room / many), longer = room % many;
    const parts = [];
    for (let index = 0, at = 0; index < many; index++) {
      const size = short + (index >= many - longer);
      parts.push(data.slice(at, at += size));
    }
    const checks = parts.map(part => remainder(part, correction[version - 1]));
    const result = [];
    for (let at = 0; at <= short; at++) for (const part of parts) if (at < part.length) result.push(part[at]);
    for (let at = 0; at < correction[version - 1]; at++) for (const check of checks) result.push(check[at]);
    return result;
  }
  function draw(data, version) {
    const size = version * 4 + 17;
    const cells = Array.from({ length: size }, () => Array(size).fill(null));
    const set = (x, y, dark) => { if (cells[y]?.[x] !== undefined) cells[y][x] = { dark: !!dark, fixed: true }; };
    for (let at = 0; at < size; at++) { set(6, at, at % 2 === 0); set(at, 6, at % 2 === 0); }
    for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {
      for (let y = -4; y <= 4; y++) for (let x = -4; x <= 4; x++) { const far = Math.max(Math.abs(x), Math.abs(y)); set(cx + x, cy + y, far !== 2 && far !== 4); }
    }
    const places = centers[version - 1], last = places.at(-1);
    for (const cx of places) for (const cy of places) {
      if (cx === 6 && cy === 6 || cx === 6 && cy === last || cx === last && cy === 6) continue;
      for (let y = -2; y <= 2; y++) for (let x = -2; x <= 2; x++) set(cx + x, cy + y, Math.max(Math.abs(x), Math.abs(y)) !== 1);
    }
    const format = mask => {
      let rest = mask;  // Error correction M is 00.
      for (let at = 0; at < 10; at++) rest = (rest << 1) ^ ((rest >> 9) * 0x537);
      const bits = (mask << 10 | rest) ^ 0x5412, bit = at => bits >> at & 1;
      for (let at = 0; at < 6; at++) set(8, at, bit(at));
      set(8, 7, bit(6)); set(8, 8, bit(7)); set(7, 8, bit(8));
      for (let at = 9; at < 15; at++) set(14 - at, 8, bit(at));
      for (let at = 0; at < 8; at++) set(size - 1 - at, 8, bit(at));
      for (let at = 8; at < 15; at++) set(8, size - 15 + at, bit(at));
      set(8, size - 8, true);
    };
    format(0);
    if (version > 6) {
      let rest = version;
      for (let at = 0; at < 12; at++) rest = (rest << 1) ^ ((rest >> 11) * 0x1f25);
      const bits = version << 12 | rest;
      for (let at = 0; at < 18; at++) { const a = size - 11 + at % 3, b = Math.floor(at / 3); set(a, b, bits >> at & 1); set(b, a, bits >> at & 1); }
    }
    let at = 0;
    for (let right = size - 1; right > 0; right -= 2) {
      if (right === 6) right = 5;
      for (let step = 0; step < size; step++) for (const x of [right, right - 1]) {
        const y = (right + 1 & 2) === 0 ? size - 1 - step : step;
        if (cells[y][x]) continue;
        cells[y][x] = { dark: at < data.length * 8 && !!(data[at >> 3] >> (7 - (at & 7)) & 1), fixed: false };
        at++;
      }
    }
    // The mask with the fewest solid squares and long runs reads best from a screen.
    const masked = mask => cells.map((row, y) => row.map((cell, x) => cell.fixed ? cell.dark : cell.dark !== !masks[mask](x, y)));
    const noise = grid => {
      let total = 0;
      for (const lines of [grid, grid[0].map((_, x) => grid.map(row => row[x]))]) for (const line of lines) {
        let run = 1;
        for (let x = 1; x < size; x++) { run = line[x] === line[x - 1] ? run + 1 : 1; total += run === 5 ? 3 : run > 5 ? 1 : 0; }
      }
      for (let y = 1; y < size; y++) for (let x = 1; x < size; x++) if (grid[y][x] === grid[y - 1][x] && grid[y][x] === grid[y][x - 1] && grid[y][x] === grid[y - 1][x - 1]) total += 3;
      return total;
    };
    const best = masks.map((_, mask) => { format(mask); return { mask, score: noise(masked(mask)) }; }).sort((a, b) => a.score - b.score)[0].mask;
    format(best);
    return masked(best);
  }
  return text => {
    const bytes = [...new TextEncoder().encode(text)];
    const version = codewords.findIndex((total, index) => total - correction[index] * blocks[index] >= bytes.length + (index < 9 ? 2 : 3)) + 1;
    if (!version) throw new RangeError('This text is too long for the QR code.');
    return draw(encode(bytes, version), version);
  };
})();

/* The code as a picture with its quiet edge. It stays dark on white in every theme, because some cameras read nothing else. */
export function qrPicture(text, label) {
  const cells = qrCode(text), size = cells.length + 8, space = 'http://www.w3.org/2000/svg';
  const picture = document.createElementNS(space, 'svg');
  for (const [name, value] of Object.entries({ viewBox: `0 0 ${size} ${size}`, role: 'img', 'aria-label': label, class: 'qr', 'shape-rendering': 'crispEdges' })) picture.setAttribute(name, value);
  const shape = (tag, attributes) => { const node = document.createElementNS(space, tag); for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value); picture.append(node); };
  shape('rect', { width: size, height: size, fill: '#fff' });
  shape('path', { fill: '#000', d: cells.flatMap((row, y) => row.map((dark, x) => dark ? `M${x + 4} ${y + 4}h1v1h-1z` : '')).join('') });
  return picture;
}
