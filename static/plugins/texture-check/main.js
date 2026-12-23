// Example plugin: a details panel, a file menu action and an action for selected files.
const IMAGE = /\.(png|jpe?g|webp)$/i;
const words = {
  size: {en: 'Size', ko: '크기', ja: 'サイズ', zh: '尺寸'},
  limit: {en: 'Up to {p}', ko: '{p} 이하', ja: '{p} 以下', zh: '不超过 {p}'},
  power: {en: 'Power of two', ko: '2의 거듭제곱', ja: '2の累乗', zh: '2 的幂'},
  prefix: {en: 'Starts with {p}', ko: '{p} 접두어', ja: '{p} で始まる', zh: '以 {p} 开头'},
  unreadable: {en: 'The size could not be read', ko: '크기를 읽지 못함', ja: 'サイズを読めません', zh: '无法读取尺寸'},
  none: {en: 'No textures are selected.', ko: '선택한 텍스처가 없습니다.', ja: 'テクスチャが選択されていません。', zh: '未选择纹理。'},
  working: {en: 'Checking {p}', ko: '검사 중 {p}', ja: 'チェック中 {p}', zh: '正在检查 {p}'},
  summary: {en: 'Textures with problems: {p}', ko: '문제가 있는 텍스처: {p}', ja: '問題のあるテクスチャ: {p}', zh: '有问题的纹理：{p}'},
  copy: {en: 'Copy result', ko: '결과 복사', ja: '結果をコピー', zh: '复制结果'},
  tag: {en: 'Add tag {p}', ko: '{p} 태그 붙이기', ja: 'タグ {p} を付ける', zh: '添加标签 {p}'},
  tagged: {en: 'Tag added', ko: '태그를 붙임', ja: 'タグを付けました', zh: '已添加标签'},
};
const say = (hub, key, p = '') => hub.text(words[key]).replace('{p}', p);

function element(tag, text, className = '') {
  const node = document.createElement(tag);
  node.textContent = text; node.className = className;
  return node;
}

// The size stands near the start of each format, so a small part of the file is enough.
function imageSize(bytes) {
  const view = new DataView(bytes), tag = at => String.fromCharCode(...new Uint8Array(bytes, at, 4));
  if (view.getUint32(0) === 0x89504e47) return [view.getUint32(16), view.getUint32(20)];
  if (tag(0) === 'RIFF' && tag(8) === 'WEBP') {
    if (tag(12) === 'VP8X') return [24, 27].map(at => 1 + view.getUint16(at, true) + (view.getUint8(at + 2) << 16));
    if (tag(12) === 'VP8 ') return [26, 28].map(at => view.getUint16(at, true) & 0x3fff);
    const bits = view.getUint32(21, true);
    return [1 + (bits & 0x3fff), 1 + (bits >>> 14 & 0x3fff)];
  }
  if (view.getUint16(0) === 0xffd8) {
    for (let at = 2; at + 9 < bytes.byteLength; at += 2 + view.getUint16(at + 2)) {
      const marker = view.getUint8(at + 1);
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) return [view.getUint16(at + 7), view.getUint16(at + 5)];
    }
  }
  throw new Error('No size');
}

async function check(hub, file) {
  const {max_size: limit, power_of_two: power, prefix} = hub.settings;
  let size;
  try { size = imageSize(await hub.readFile(file.path, {start: 0, end: Math.min(file.size, 256 * 1024)})); }
  catch { return {file, checks: [{ok: false, text: say(hub, 'unreadable')}]}; }
  return {file, size: size.join(' × '), checks: [
    {ok: Math.max(...size) <= Number(limit), text: say(hub, 'limit', limit)},
    ...(power ? [{ok: size.every(value => (value & value - 1) === 0), text: say(hub, 'power')}] : []),
    ...(prefix ? [{ok: file.name.startsWith(prefix), text: say(hub, 'prefix', prefix)}] : []),
  ]};
}
const problems = result => result.checks.filter(item => !item.ok).map(item => item.text).join(', ');
const line = result => [result.file.path, result.size ?? '-', problems(result) || 'OK'].join('\t');
const current = context => context.files.find(file => file.path === context.file);

export default {
  async panel(hub, context) {
    const result = await check(hub, current(context));
    if (result.size) document.body.append(element('div', `${say(hub, 'size')}: ${result.size}`, 'muted'));
    document.body.append(...result.checks.map(item => element('div', `${item.ok ? '✓' : '✕'} ${item.text}`, item.ok ? 'ok' : 'bad')));
  },
  actions: {
    async copy(hub, context) { await hub.copy(line(await check(hub, current(context)))); },
  },
  batch: {
    async report(hub, context) {
      const files = context.files.filter(file => IMAGE.test(file.name)), status = element('p', '');
      document.body.append(status);
      if (!files.length) { status.textContent = say(hub, 'none'); return; }
      const results = [];
      for (const file of files) {
        status.textContent = say(hub, 'working', `${results.length + 1} / ${files.length}`);
        results.push(await check(hub, file));
      }
      const bad = results.filter(problems), assets = [...new Set(bad.map(({file}) => file.asset).filter(Boolean))];
      status.textContent = say(hub, 'summary', `${bad.length} / ${files.length}`);
      const buttons = element('p', '', 'row'), copy = element('button', say(hub, 'copy')), {tag} = hub.settings;
      copy.onclick = () => hub.copy(results.map(line).join('\n'));
      buttons.append(copy);
      if (assets.length && tag) {
        const mark = element('button', say(hub, 'tag', tag), 'primary');
        mark.onclick = async () => {
          mark.disabled = true;
          await hub.addTag(assets, tag);
          mark.textContent = say(hub, 'tagged');
        };
        buttons.append(mark);
      }
      const table = document.createElement('table');
      for (const result of bad) {
        const row = table.insertRow(), open = element('button', result.file.name);
        open.title = result.file.path;
        open.onclick = () => hub.open(result.file.path);
        row.insertCell().append(open);
        row.insertCell().textContent = result.size ?? '';
        row.insertCell().append(element('span', problems(result), 'bad'));
      }
      document.body.append(buttons, table);
    },
  },
};
