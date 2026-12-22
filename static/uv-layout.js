// UV layout data for the viewer's UV view. No DOM or Three.js, so the Node checks can import it.
export const uvAttributes = ['uv', 'uv1', 'uv2', 'uv3'];
const margin = 1e-4;

// Meshes are [mesh, original material or material array] pairs.
export function uvChannels(meshes) {
  return uvAttributes.flatMap((name, channel) => meshes.some(([mesh]) => mesh.geometry.attributes[name]) ? [channel] : []);
}

// A slot is a material name: glTF loading clones one material into several objects per vertex format.
export const slotKey = material => material.name || material;

// One slot per material in first-use order (so colours stay put across UV sets). Faces and edges index into
// the slot's own points; bounds always includes the 0..1 square.
export function uvLayout(meshes, channel) {
  const name = uvAttributes[channel], slots = new Map(), bounds = [0, 0, 1, 1];
  let missing = 0;
  for (const [mesh, original] of meshes) {
    const {geometry} = mesh, uv = geometry.attributes[name], {index, drawRange} = geometry;
    if (!uv) missing++;
    const total = index?.count ?? geometry.attributes.position.count;
    const end = Math.min(total, drawRange.start + drawRange.count);
    const entries = [original].flat();
    for (const group of Array.isArray(original) ? geometry.groups : [{start: 0, count: total, materialIndex: 0}]) {
      const material = entries[group.materialIndex];
      const start = Math.max(0, drawRange.start, group.start);
      const count = Math.floor((Math.min(end, group.start + group.count) - start) / 3) * 3;
      if (count < 3 || !material?.visible) continue;
      const key = slotKey(material);
      if (!slots.has(key)) slots.set(key, {material, ranges: []});
      const {ranges} = slots.get(key);
      // Nodes that share a geometry share its islands; drawing them twice would read as overlapping UVs.
      if (uv && !ranges.some(range => range.uv === uv && range.index === index && range.start === start && range.count === count)) {
        ranges.push({uv, index, start, count});
      }
    }
  }
  return {missing, bounds, slots: [...slots.values()].map(({material, ranges}) => slotLayout(material, ranges, bounds))};
}

function slotLayout(material, ranges, bounds) {
  const corners = ranges.reduce((sum, range) => sum + range.count, 0);
  const points = new Float32Array(2 * corners), faces = new Uint32Array(corners), edges = new Uint32Array(2 * corners);
  const remaps = new Map();
  let vertices = 0, face = 0;
  for (const {uv, index, start, count} of ranges) {
    let remap = remaps.get(uv);
    if (!remap) remaps.set(uv, remap = new Int32Array(uv.count));
    for (let i = start; i < start + count; i++) {
      const source = index ? index.getX(i) : i;
      if (!remap[source]) {
        const u = uv.getX(source), v = uv.getY(source);
        points[2 * vertices] = u; points[2 * vertices + 1] = v;
        remap[source] = ++vertices;
        if (u < bounds[0]) bounds[0] = u;
        if (v < bounds[1]) bounds[1] = v;
        if (u > bounds[2]) bounds[2] = u;
        if (v > bounds[3]) bounds[3] = v;
      }
      faces[face++] = remap[source] - 1;
    }
  }
  const outsidePoint = id => points[2 * id] < -margin || points[2 * id] > 1 + margin ||
    points[2 * id + 1] < -margin || points[2 * id + 1] > 1 + margin;
  const seen = new Set();
  let edge = 0, outside = 0;
  for (let i = 0; i < face; i += 3) {
    if (outsidePoint(faces[i]) || outsidePoint(faces[i + 1]) || outsidePoint(faces[i + 2])) outside++;
    for (let side = 0; side < 3; side++) {
      const a = faces[i + side], b = faces[i + (side + 1) % 3];
      const key = a < b ? a * corners + b : b * corners + a;
      if (seen.has(key)) continue;
      seen.add(key); edges[edge++] = a; edges[edge++] = b;
    }
  }
  return {material, points: points.subarray(0, 2 * vertices), faces, edges: edges.subarray(0, edge),
    triangles: face / 3, outside};
}
