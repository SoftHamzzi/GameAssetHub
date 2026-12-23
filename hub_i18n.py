"""Message envelopes for the web UI; preserve Korean strings on CLI/MCP surfaces."""

from functools import cache
import json
from pathlib import Path
import re

LOCALES = ('ko', 'en', 'ja', 'zh')


def msg(message_id, **params):
    return dict(id=message_id, params=params)


@cache
def _table(lang):
    return json.loads((Path(__file__).resolve().parent / f'static/locales/{lang}.json').read_text(encoding='utf-8'))


def said(value, lang):
    if not isinstance(value, dict):
        return value
    return re.sub(r'\{(\w+)\}', lambda match: str(said(value['params'][match[1]], lang)), _table(lang)[value['id']])


def korean(value):
    return said(value, 'ko')
