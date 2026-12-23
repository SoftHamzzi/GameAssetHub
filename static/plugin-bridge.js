import {t as $t, MessageError as $MessageError, errorText} from './i18n.js';

const MAX_DOWNLOAD = 64 * 1024 ** 2;

const isText = (value, limit) => typeof value === 'string' && value.length > 0 && value.length <= limit;
const isRange = value => value === undefined || Number.isSafeInteger(value?.start) && Number.isSafeInteger(value.end) &&
  value.start >= 0 && value.end > value.start;

// Everything a plugin can ask for. A plugin runs in a frame it controls fully, so each message is
// checked here: the operation, the permission the user gave, the arguments, and that the file or
// asset is one the user opened this plugin on.
const operations = {
  readFile: {permission: 'files', valid: (scope, path, range) => scope.paths.has(path) && isRange(range),
    run: (host, path, range) => host.read(path, range)},
  addTag: {permission: 'tags', valid: (scope, ids, tag) => scope.owns(ids) && isText(tag, 32),
    run: (host, ids, tag) => host.tag(ids, {add_tag: tag})},
  removeTag: {permission: 'tags', valid: (scope, ids, tag) => scope.owns(ids) && isText(tag, 32),
    run: (host, ids, tag) => host.tag(ids, {remove_tag: tag})},
  copy: {permission: 'clipboard', valid: (scope, text) => isText(text, 1024 ** 2), run: (host, text) => host.copy(text)},
  download: {permission: 'download',
    valid: (scope, name, blob) => isText(name, 120) && !/[\\/:*?"<>|\x00-\x1f]/.test(name) && !name.startsWith('.') &&
      blob instanceof Blob && blob.size <= MAX_DOWNLOAD,
    run: (host, name, blob) => host.download(blob, name)},
  notify: {valid: (scope, text) => isText(text, 300), run: (host, text) => host.notify(text)},
  open: {valid: (scope, path) => scope.paths.has(path), run: (host, path) => host.open(path)},
};

export function makeBridge({permissions, context, host}) {
  const assets = new Set(context.assets.map(asset => asset.id));
  const scope = {
    paths: new Set(context.files.map(file => file.path)),
    owns: ids => Array.isArray(ids) && ids.length > 0 && ids.length <= 5000 && ids.every(id => assets.has(id)),
  };
  return async function answer({id, op, args}) {
    try {
      const operation = Object.hasOwn(operations, op) ? operations[op] : null;
      if (!operation || !Array.isArray(args)) throw new $MessageError($t('plugin_unknown_call', {p1: String(op).slice(0, 40)}));
      if (operation.permission && !permissions.includes(operation.permission)) {
        throw new $MessageError($t('plugin_not_allowed', {p1: operation.permission}));
      }
      if (!operation.valid(scope, ...args)) throw new $MessageError($t('plugin_bad_call', {p1: op}));
      return {id, value: await operation.run(host, ...args)};
    } catch (error) {
      return {id, error: String(errorText(error))};
    }
  };
}
