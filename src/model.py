"""DeepSeek Chat Completions with a shared local budget ledger."""

import fcntl
import os
import json
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import CLOCK_REALTIME, clock_gettime

ROOT = Path(__file__).resolve().parents[1]
SHARED_ROOT = Path(subprocess.check_output(
    ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
    text=True,
).strip()).parent
LEDGER = SHARED_ROOT / 'artifacts' / 'raw' / 'api_costs.jsonl'
MODEL = 'deepseek-flash'
URL = 'https://api.deepseek.com/chat/completions'
NANO_USD_PER_DOLLAR = 1_000_000_000
BUDGET = 20 * NANO_USD_PER_DOLLAR
EXCEPTION_RESERVE = NANO_USD_PER_DOLLAR
# Integer nano-USD per token, at peak rates. Reserve the entire advertised context.
INPUT_CACHE_HIT, INPUT_CACHE_MISS, OUTPUT = 6, 300, 1200
CONTEXT_LIMIT = 1_048_576


class BudgetLimit(RuntimeError):
    pass


class TransientModelError(RuntimeError):
    pass


@contextmanager
def locked_ledger():
    with LEDGER.open('r+', encoding='utf-8') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        yield handle


def append_event(handle, **event):
    handle.seek(0, os.SEEK_END)
    # The simulator freezes datetime.now(), but the ledger needs the host's wall clock.
    utc = datetime.fromtimestamp(clock_gettime(CLOCK_REALTIME), timezone.utc).isoformat()
    handle.write(json.dumps({'utc': utc, **event}) + '\n')
    handle.flush()
    os.fsync(handle.fileno())


def complete(messages, *, purpose, max_tokens=512, tools=None, tool_choice=None, json_output=False):
    # All provider dispatches in this checkout share the stage-aware trusted transport.
    from src.upstream_budget import make_http_client

    if type(max_tokens) is not int or not 1 <= max_tokens <= 1024:
        raise ValueError('max_tokens must be between 1 and 1024 for this experiment.')
    payload = {
        'model': MODEL,
        'messages': messages,
        'thinking': {'type': 'disabled'},
        'max_tokens': max_tokens,
    }
    if tools:
        payload['tools'] = tools
    if tool_choice is not None:
        payload['tool_choice'] = tool_choice
    if json_output:
        payload['response_format'] = {'type': 'json_object'}

    with make_http_client(purpose, max_calls=40, max_output_tokens=max_tokens) as client:
        return client.post(URL, json=payload).json()
