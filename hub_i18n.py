"""Message envelopes for the web UI; preserve Korean strings on CLI/MCP surfaces."""

from functools import cache
import json
from pathlib import Path
import re

LOCALES = ('ko', 'en', 'ja', 'zh')


def msg(message_id, **params):
    return dict(id=message_id, params=params)


@cache
def _korean_table():
    return json.loads((Path(__file__).resolve().parent / 'static/locales/ko.json').read_text(encoding='utf-8'))


def korean(value):
    if not isinstance(value, dict):
        return value
    return re.sub(r'\{(\w+)\}', lambda match: str(korean(value['params'][match[1]])), _korean_table()[value['id']])
