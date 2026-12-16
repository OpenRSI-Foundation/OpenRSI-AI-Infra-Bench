"""Closed-loop HTTP/SSE client for the OpenAI-compatible chat endpoint."""
import asyncio
import base64
import json
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from errors import EvaluationFailure

CONCURRENCY = 32
REQUEST_TIMEOUT_S = 600
MAX_RESPONSE_BYTES = 64 * 1024**2
MAX_TOKENS_PER_PAGE = 4096
IMAGE_MODE = {'page': 'gundam', 'doc': 'base'}
INSTRUCTION = 'Multi page parsing.'
MODEL_NAME = 'baidu/Unlimited-OCR-2'
# Every answer opens with these markers, so they say nothing about the first decoded token.
MARKERS = ('<PAGE>', '<BLOCK>')
OPENING = re.compile(r'(?:<PAGE>|<BLOCK>|\s)*')


class ProtocolError(ValueError):
    """The response breaks the HTTP/SSE contract."""


@dataclass(frozen=True)
class Output:
    text: str
    finish: str
    prompt_tokens: int
    completion_tokens: int
    latency: float
    ttft: float | None = None
    intervals: tuple[float, ...] = field(default=())
    deltas: int = 0


def build_body(images: list[bytes], kind: str, stream: bool) -> bytes:
    """Pages in order, then one text part with a `<PAGE><image>` slot for each of them."""
    content: list[dict[str, Any]] = [
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(b).decode()}}
        for b in images]
    content.append({'type': 'text', 'text': '<PAGE><image>' * len(images) + INSTRUCTION})
    body = {'model': MODEL_NAME, 'messages': [{'role': 'user', 'content': content}], 'temperature': 0,
            'max_tokens': MAX_TOKENS_PER_PAGE * len(images), 'skip_special_tokens': False,
            'images_config': {'image_mode': IMAGE_MODE[kind]}, 'stream': stream}
    return json.dumps({**body, 'stream_options': {'include_usage': True}} if stream else body).encode()


def load_bodies(root: Path, requests: list[list[str]], kind: str, stream: bool) -> list[bytes]:
    return [build_body([(root / page).with_suffix('.png').read_bytes() for page in pages], kind, stream)
            for pages in requests]


def token_counts(usage: Any) -> tuple[int, int]:
    counts = (usage.get('prompt_tokens'), usage.get('completion_tokens')) if isinstance(usage, dict) else (None, None)
    if any(type(c) is not int or c <= 0 for c in counts):
        raise ProtocolError('usage must report positive prompt and completion tokens')
    return counts


def past_opening(text: str) -> bool:
    """Whether `text` holds more than the opening markers, a partly sent marker included."""
    rest = OPENING.sub('', text, count=1)
    return bool(rest) and not any(marker.startswith(rest) for marker in MARKERS)


class StreamParser:
    """Collects one SSE chat stream; `feed` takes a line and its arrival time."""

    def __init__(self, start: float) -> None:
        self._start = start
        self._parts: list[str] = []
        self._times: list[float] = []
        self._opening = ''
        self._first: float | None = None
        self._finish: str | None = None
        self._usage: Any = None
        self._done = False

    def feed(self, line: str, now: float) -> None:
        if not line or line.startswith(':'):
            return
        if self._done or not line.startswith('data:'):
            raise ProtocolError('unexpected line in the event stream')
        payload = line[5:].strip()
        if payload == '[DONE]':
            self._done = True
            return
        event = json.loads(payload)
        if not isinstance(event, dict) or 'error' in event:
            raise ProtocolError('error event in the stream')
        if usage := event.get('usage'):
            if self._usage:
                raise ProtocolError('more than one usage record')
            self._usage = usage
        choices = event.get('choices') or []
        if len(choices) > 1:
            raise ProtocolError('more than one choice')
        for choice in choices:
            self._add(choice, now)

    def _add(self, choice: dict[str, Any], now: float) -> None:
        delta = (choice.get('delta') or {}).get('content')
        if delta:
            if not isinstance(delta, str) or self._finish:
                raise ProtocolError('text after the finish reason')
            self._parts.append(delta)
            self._times.append(now)
            if self._first is None:
                self._opening += delta
                if past_opening(self._opening):
                    self._first = now
        self._finish = choice.get('finish_reason') or self._finish

    def result(self, end: float) -> Output:
        if not self._done or self._first is None or not isinstance(self._finish, str):
            raise ProtocolError('incomplete stream')
        prompt, completion = token_counts(self._usage)
        return Output(text=''.join(self._parts), finish=self._finish, prompt_tokens=prompt,
                      completion_tokens=completion, latency=end - self._start, ttft=self._first - self._start,
                      intervals=tuple(b - a for a, b in zip(self._times, self._times[1:])), deltas=len(self._times))


async def read_stream(response: Any, start: float) -> Output:
    if 'text/event-stream' not in response.headers.get('Content-Type', ''):
        raise ProtocolError('streaming responses must be text/event-stream')
    parser, size = StreamParser(start), 0
    async for raw in response.content:
        size += len(raw)
        if size > MAX_RESPONSE_BYTES:
            raise ProtocolError('oversized response')
        parser.feed(raw.decode().strip(), time.perf_counter())
    return parser.result(time.perf_counter())


async def read_json(response: Any, start: float) -> Output:
    raw = await response.content.read(MAX_RESPONSE_BYTES)
    while len(raw) < MAX_RESPONSE_BYTES and (more := await response.content.read(MAX_RESPONSE_BYTES)):
        raw += more
    end = time.perf_counter()
    item = json.loads(raw)
    choice = item['choices'][0]
    text, finish = choice['message']['content'], choice['finish_reason']
    if not isinstance(text, str) or not text or not isinstance(finish, str):
        raise ProtocolError('missing text or finish reason')
    prompt, completion = token_counts(item.get('usage'))
    return Output(text=text, finish=finish, prompt_tokens=prompt, completion_tokens=completion, latency=end - start)


async def send(session: Any, url: str, body: bytes, stream: bool) -> Output:
    import aiohttp
    start = time.perf_counter()
    try:
        async with session.post(url, data=body, headers={'Content-Type': 'application/json'},
                                allow_redirects=False) as response:
            if response.status != 200:
                raise EvaluationFailure('candidate_runtime', 'http_status', 'Read the server log lines above.',
                                        condition=f'HTTP {response.status}')
            return await (read_stream if stream else read_json)(response, start)
    except TimeoutError:
        raise EvaluationFailure('candidate_runtime', 'request_timeout', 'No request is retried.',
                                condition=f'a request took more than {REQUEST_TIMEOUT_S} s') from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError, aiohttp.ClientError) as exc:
        raise EvaluationFailure('candidate_invalid', 'response_protocol',
                                'Keep the chat completion and SSE formats of the stock server.',
                                condition=f'{type(exc).__name__}: {exc}'[:300]) from None


async def run_pass(base_url: str, bodies: list[bytes], stream: bool) -> tuple[list[Output], float]:
    """Send every body once at fixed concurrency, in order; return the outputs and the wall time."""
    import aiohttp
    queue = deque(enumerate(bodies))
    outputs: dict[int, Output] = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S), trust_env=False,
                                     connector=aiohttp.TCPConnector(limit=CONCURRENCY), read_bufsize=2**22) as session:
        async def worker() -> None:
            while queue:
                index, body = queue.popleft()
                outputs[index] = await send(session, base_url + '/v1/chat/completions', body, stream)

        started = time.perf_counter()
        tasks = [asyncio.create_task(worker()) for _ in range(CONCURRENCY)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        wall = time.perf_counter() - started
    return [outputs[i] for i in range(len(bodies))], wall
