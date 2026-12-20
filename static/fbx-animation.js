const transformNode = /^(?:T|R|S|DeformPercent)$/;

// FBXLoader r170 recognizes axis links by substring and assumes the destination
// is a supported curve node. Scalar custom properties can contain those same
// letters (e.g. in Unreal animation exports). Keep those links opaque to the
// loader without changing their length, connection order, or the source file.
export function prepareFbx(buffer, text) {
  let upAxis = 1, upSign = 1;
  if (text !== null) {
    const global = /^GlobalSettings\s*:[\s\S]*?^}/m.exec(text)?.[0] ?? '';
    for (const [, name, value] of global.matchAll(/^\s*P:\s*"(UpAxis|UpAxisSign)"(?:\s*,\s*"[^"]*"){3}\s*,\s*(-?\d+)/gm)) {
      if (name === 'UpAxis') upAxis = Number(value);
      else upSign = Number(value);
    }
    const custom = new Set();
    for (const [, id, name] of text.matchAll(/^\s*AnimationCurveNode:\s*(-?\d+)\s*,\s*"AnimCurveNode::([^"]*)"/gm)) {
      if (!transformNode.test(name)) custom.add(id);
    }
    if (!custom.size) return {buffer, upAxis, upSign};
    const normalized = text.replace(/^(\s*C:\s*"OP"\s*,\s*-?\d+\s*,\s*(-?\d+)\s*,\s*")([^"]*)(")/gm,
      (link, start, target, property, end) => custom.has(target) ? start + property.replace(/[XYZ]/g, c => c.toLowerCase()) + end : link);
    return {buffer: normalized === text ? buffer : new TextEncoder().encode(normalized).buffer, upAxis, upSign};
  }
  const data = new DataView(buffer), bytes = new Uint8Array(buffer);
  if (bytes.length < 27) return {buffer, upAxis, upSign};
  const decode = new TextDecoder();
  const wide = data.getUint32(23, true) >= 7500, word = wide ? 8 : 4, header = 3 * word + 1;
  const offset = wide ? i => Number(data.getBigUint64(i, true)) : i => data.getUint32(i, true);
  function* records(start, limit) {
    while (start + header <= limit) {
      const end = offset(start), propertyStart = start + header + bytes[start + header - 1];
      const childStart = propertyStart + offset(start + 2 * word);
      if (end <= start || end > limit || childStart > end) return;
      yield {tag: decode.decode(bytes.subarray(start + header, propertyStart)), propertyStart, childStart, end};
      start = end;
    }
  }
  function identifier(at, limit) {
    if (bytes[at] === 76 && at + 9 <= limit) return {value: data.getBigInt64(at + 1, true), next: at + 9}; // L
    if (bytes[at] === 73 && at + 5 <= limit) return {value: BigInt(data.getInt32(at + 1, true)), next: at + 5}; // I
  }
  function string(at, limit) {
    if (bytes[at] !== 83 || at + 5 > limit) return; // S
    const start = at + 5, end = start + data.getUint32(at + 1, true);
    if (end <= limit) return {start, end};
  }
  const custom = new Set();
  let links;
  for (const {tag, childStart, end} of records(27, bytes.length)) {
    if (tag === 'Connections') links = {childStart, end};
    if (tag === 'GlobalSettings') {
      for (const settings of records(childStart, end)) {
        if (settings.tag !== 'Properties70') continue;
        for (const prop of records(settings.childStart, settings.end)) {
          const name = prop.tag === 'P' && string(prop.propertyStart, prop.childStart);
          if (!name) continue;
          const key = decode.decode(bytes.subarray(name.start, name.end));
          if (key !== 'UpAxis' && key !== 'UpAxisSign') continue;
          let field = name;
          for (let i = 0; i < 3 && field; i++) field = string(field.end, prop.childStart);
          const value = field && identifier(field.end, prop.childStart);
          if (!value) continue;
          if (key === 'UpAxis') upAxis = Number(value.value);
          else upSign = Number(value.value);
        }
      }
    }
    if (tag !== 'Objects') continue;
    for (const node of records(childStart, end)) {
      if (node.tag !== 'AnimationCurveNode') continue;
      const id = identifier(node.propertyStart, node.childStart);
      const name = id && string(id.next, node.childStart);
      if (!name) continue;
      const attr = decode.decode(bytes.subarray(name.start, name.end)).split('\0', 1)[0];
      if (!transformNode.test(attr)) custom.add(id.value);
    }
  }
  if (!links || !custom.size) return {buffer, upAxis, upSign};
  for (const link of records(links.childStart, links.end)) {
    if (link.tag !== 'C') continue;
    const type = string(link.propertyStart, link.childStart);
    if (!type || type.end - type.start !== 2 || bytes[type.start] !== 79 || bytes[type.start + 1] !== 80) continue; // OP
    const source = identifier(type.end, link.childStart);
    const target = source && identifier(source.next, link.childStart);
    if (!target || !custom.has(target.value)) continue;
    const property = string(target.next, link.childStart);
    if (property) for (let i = property.start; i < property.end; i++) {
      if (bytes[i] >= 88 && bytes[i] <= 90) bytes[i] += 32; // X/Y/Z
    }
  }
  return {buffer, upAxis, upSign};
}
