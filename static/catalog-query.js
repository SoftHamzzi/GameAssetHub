import {nameOrder as $nameOrder} from './i18n.js';
const names = $nameOrder({sensitivity: 'base', numeric: true});
const reviewOrder = ['changes', 'unreviewed', 'hold', 'approved'];
const byName = (a, b) => names.compare(a.name, b.name);
const order = {
  'name-asc': byName,
  'name-desc': (a, b) => byName(b, a),
  'mtime-desc': (a, b) => b.mtime - a.mtime,
  'mtime-asc': (a, b) => a.mtime - b.mtime,
  'size-desc': (a, b) => b.total_size - a.total_size,
  'size-asc': (a, b) => a.total_size - b.total_size,
  status: (a, b) => reviewOrder.indexOf(a.status) - reviewOrder.indexOf(b.status),
};

export function browseAssets(assets, {folder, stages, reviews, kind, starred, category, members}, query, sort) {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return assets.filter(asset => (!members || members.has(asset.id)) &&
    (!category || asset.category === category) && (!folder || asset.folders.includes(folder)) &&
    stages.every(stage => asset.stages.includes(stage)) &&
    (!reviews.size || reviews.has(asset.status)) && (!kind || asset.kinds.includes(kind)) &&
    (!starred || asset.starred) && terms.every(term => asset.search.includes(term)))
    .sort((a, b) => order[sort](a, b) || byName(a, b) || names.compare(a.id, b.id));
}
