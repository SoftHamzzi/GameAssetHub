"""Print connection settings for the same project and state selected by the web hub."""

import json
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
TOOL_NAME = 'game-asset-hub'
CLIENTS = ('omp', 'claude', 'codex', 'cursor', 'generic')


def mcp_config(client, root, config_path=None, *, state_dir=None, title=None):
    args = ['-B', str(HOME / 'mcp_server.py'), '--root', str(root)]
    if config_path is not None:
        args.extend(('--config', str(config_path)))
    else:
        args.append('--no-config')
    if state_dir is not None:
        args.extend(('--state-dir', str(state_dir)))
    if title is not None:
        args.extend(('--title', title))
    entry = dict(command=sys.executable, args=args)
    if client in ('omp', 'claude'):
        entry['type'] = 'stdio'
    return {('mcp_servers' if client == 'codex' else 'mcpServers'): {TOOL_NAME: entry}}


def mcp_snippets(root, config_path=None, **overrides):
    snippets = {}
    for client in CLIENTS[:-1]:
        config = mcp_config(client, root, config_path, **overrides)
        if client == 'codex':
            entry = config['mcp_servers'][TOOL_NAME]
            snippets[client] = f'[mcp_servers.{TOOL_NAME}]\n' + '\n'.join(
                f'{key} = {json.dumps(value, ensure_ascii=False)}' for key, value in entry.items()) + '\n'
        else:
            snippets[client] = json.dumps(config, ensure_ascii=False, indent=2) + '\n'
    return snippets


def cli_overrides(config, state_dir, title):
    return {**config, **{key: value for key, value in (('state_dir', state_dir), ('title', title)) if value is not None}}
