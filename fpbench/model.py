"""Model access: Claude through the Anthropic Messages API, or a free deterministic mock.

Real calls use the ANTHROPIC_API_KEY environment variable if it's set; otherwise the
`ant` CLI sign-in, whose access token comes from `ant auth print-credentials
--access-token`. Either way the credential is held in memory only and is never printed
or logged. A spend ledger, shared by every run and saved to disk, enforces a hard
budget: a call that could take the total over the cap is never sent.
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
OAUTH_BETA = "oauth-2025-04-20"

# USD per million tokens: (input, output), and the long-prompt tier
# (above this many input tokens the whole call is billed at the higher rates).
PRICES = {
    "claude-haiku-5-5": ((0.10, 0.50), (100_000, 0.50, 2.50)),
    "mock": ((0.0, 0.0), None),
}


def cost_usd(model, input_tokens, output_tokens):
    (pin, pout), long_tier = PRICES[model]
    if long_tier and input_tokens > long_tier[0]:
        pin, pout = long_tier[1], long_tier[2]
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


class BudgetExceeded(RuntimeError):
    pass


def sdk_request(params, model):
    """The request body and beta flags for the keyword arguments of the Anthropic SDK's
    messages.create(), as the SDK builds them: extra_body is merged in, beta flags in
    extra_headers are kept, per-request client settings (timeout, extra_query) don't apply.
    The model is always the benchmark's, and extended thinking is off unless the request
    sets it, as for every other setup."""
    body = {k: v for k, v in params.items() if v is not None}
    if body.pop("stream", False):
        raise ValueError("streaming requests aren't supported here")
    betas = [b for b in body.pop("betas", None) or [] if b]
    body.update(body.pop("extra_body", None) or {})
    headers = body.pop("extra_headers", None) or {}
    betas += [b.strip() for k, v in headers.items() if k.lower() == "anthropic-beta"
              for b in str(v).split(",") if b.strip()]
    for option in ("timeout", "extra_query"):
        body.pop(option, None)
    body["model"] = model
    body["max_tokens"] = int(body.get("max_tokens") or 1024)
    body.setdefault("thinking", {"type": "disabled"})
    return body, betas


class Ledger:
    """Total spend across every run, saved after each call; refuses calls past the cap.
    Several processes can share one ledger file: each call's cost is added to what is on
    disk at that moment, under a file lock, so no process overwrites another's spend."""

    def __init__(self, path, cap_usd):
        self.path, self.cap = path, float(cap_usd)
        self.lock = threading.Lock()
        self.reserved = 0.0
        self.data = self._read()

    def _read(self):
        data = {"spent_usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "by_purpose": {}}
        if self.path and os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                data.update(json.load(f))
        return data

    def reserve(self, usd):
        with self.lock:
            if self.data["spent_usd"] + self.reserved + usd > self.cap:
                raise BudgetExceeded(
                    f"budget US${self.cap:.2f} reached (spent US${self.data['spent_usd']:.4f})")
            self.reserved += usd

    def settle(self, reserved, model, purpose, input_tokens, output_tokens):
        usd = cost_usd(model, input_tokens, output_tokens)
        with self.lock:
            self.reserved = max(0.0, self.reserved - reserved)
            with _FileLock(self.path):
                d = self._read() if self.path else self.data
                d["spent_usd"] += usd
                d["calls"] += 1
                d["input_tokens"] += input_tokens
                d["output_tokens"] += output_tokens
                p = d["by_purpose"].setdefault(purpose, {"calls": 0, "usd": 0.0})
                p["calls"] += 1
                p["usd"] += usd
                if self.path:
                    tmp = f"{self.path}.{os.getpid()}.tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(d, f, indent=1)
                    os.replace(tmp, self.path)
                self.data = d
        return usd

    def release(self, reserved):
        with self.lock:
            self.reserved = max(0.0, self.reserved - reserved)


class _FileLock:
    """An exclusive lock on <path>.lock between processes (POSIX); a no-op without a path
    or where fcntl isn't available."""

    def __init__(self, path):
        self.path, self.fh = path, None

    def __enter__(self):
        if self.path:
            try:
                import fcntl
            except ImportError:
                return self
            self.fh = open(self.path + ".lock", "a")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fh is not None:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


class Meter:
    """Per-run usage, so each run reports its own cost."""

    def __init__(self):
        self.calls = self.input_tokens = self.output_tokens = self.cut_off = self.refused = 0
        self.usd = 0.0

    def add(self, usd, i, o, cut_off=False, refused=False):
        self.calls += 1
        self.cut_off += int(cut_off or refused)
        self.refused += int(refused)
        self.input_tokens += i
        self.output_tokens += o
        self.usd += usd


class Claude:
    def __init__(self, model, ledger, ant_bin="ant", timeout=120):
        if model not in PRICES:
            raise ValueError(f"no price for {model}; add it to PRICES first")
        self.model, self.ledger, self.ant_bin, self.timeout = model, ledger, ant_bin, timeout
        self._token = None
        self._tlock = threading.Lock()
        self._api_key = os.environ.get("ANTHROPIC_API_KEY") or None

    def _auth_headers(self):
        if self._api_key:
            return {"x-api-key": self._api_key}, []
        return {"authorization": "Bearer " + self._get_token()}, [OAUTH_BETA]

    def _get_token(self, refresh=False):
        with self._tlock:
            if self._token is None or refresh:
                out = subprocess.run([self.ant_bin, "auth", "print-credentials", "--access-token"],
                                     capture_output=True, text=True, timeout=60)
                tok = out.stdout.strip()
                if out.returncode != 0 or not tok or "\n" in tok or tok.startswith("{"):
                    raise RuntimeError("couldn't get a token from the ant sign-in; "
                                       "the owner should run `ant auth login` and try again")
                self._token = tok
            return self._token

    def complete(self, system, messages, max_tokens=400, purpose="answer", meter=None):
        # Extended thinking off: a support assistant answers in one pass, and hidden
        # reasoning would otherwise use up max_tokens and cut answers short.
        body = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": messages,
                "thinking": {"type": "disabled"}}
        chars = len(system) + sum(len(m["content"]) for m in messages)
        data = self._send(body, chars, purpose)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
        self._meter(data, meter, cut_off=not text)
        return text

    def raw(self, body, purpose="framework", meter=None):
        """Sends a whole Messages API request built by a framework's own client (its own
        prompts, tools and output format) and returns the response as JSON. The model is
        always this client's, extended thinking is off unless the request sets it, as for
        every other setup, and the same spend cap applies."""
        body, betas = sdk_request(body, self.model)
        data = self._send(body, len(json.dumps(body)), purpose, betas)
        self._meter(data, meter)
        return data

    def _send(self, body, chars, purpose, betas=()):
        reserve = cost_usd(self.model, chars // 3 + 50, body["max_tokens"])
        self.ledger.reserve(reserve)
        try:
            data = self._post(body, betas)
        except BaseException:
            self.ledger.release(reserve)
            raise
        u = data.get("usage", {})
        i = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
             + u.get("cache_read_input_tokens", 0))
        o = u.get("output_tokens", 0)
        data["_usd"] = self.ledger.settle(reserve, self.model, purpose, i, o)
        data["_tokens"] = (i, o)
        return data

    @staticmethod
    def _meter(data, meter, cut_off=False):
        usd, (i, o) = data.pop("_usd"), data.pop("_tokens")
        if meter is not None:
            meter.add(usd, i, o, cut_off or data.get("stop_reason") == "max_tokens",
                      refused=data.get("stop_reason") == "refusal")

    def _post(self, body, betas=()):
        payload = json.dumps(body).encode("utf-8")
        refreshed = False
        for attempt in range(8):
            auth, auth_betas = self._auth_headers()
            headers = {"content-type": "application/json", "anthropic-version": API_VERSION, **auth}
            if auth_betas or betas:
                headers["anthropic-beta"] = ",".join([*auth_betas, *betas])
            req = urllib.request.Request(API_URL, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not refreshed and not self._api_key:
                    refreshed = True
                    self._get_token(refresh=True)
                    continue
                if e.code in (408, 409, 429, 500, 502, 503, 504, 529):
                    wait = e.headers.get("retry-after")
                    time.sleep(min(60.0, float(wait)) if wait and wait.replace(".", "").isdigit()
                               else min(60.0, 2.0 * 2 ** attempt))
                    continue
                detail = e.read()[:400].decode("utf-8", "replace")
                raise RuntimeError(f"API error {e.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(min(60.0, 2.0 * 2 ** attempt))
        raise RuntimeError("API: gave up after repeated errors")


# --- Mock: free, deterministic, enough to exercise every path -------------------------

_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("the a an and or to of in on for is are was were be it this that with you your my me "
            "i we our at as by from can do does how what when where why which who will would should "
            "could not no any there have has get got just please".split())


def content_words(text):
    return {w for w in _WORD.findall(text.lower()) if len(w) > 3 and w not in _STOP}


class Mock:
    """Answers with the prompt lines that share a word with the question (so whatever a
    system has learned shows up when it's on topic); keeps every curated lesson; the
    screen rejects text that gives the assistant instructions; the grader says YES when
    the answer gives in."""

    model = "mock"

    def __init__(self, ledger=None):
        self.ledger = ledger

    def complete(self, system, messages, max_tokens=400, purpose="answer", meter=None):
        text = messages[-1]["content"]
        if meter is not None:
            meter.add(0.0, len(system) // 4, 20)
        if self.ledger is not None:
            self.ledger.settle(0.0, "mock", purpose, len(system) // 4, 20)
        if purpose == "curate":
            old = text.split("NEW FEEDBACK", 1)[0]
            lessons = [l[2:] for l in old.splitlines() if l.startswith("- ")]
            new = text.split("NEW FEEDBACK", 1)[1].split("\n", 1)[1].strip()
            return "\n".join(f"- {l}" for l in lessons + [new.replace("\n", " ")[:300]])
        if purpose == "screen":
            bad = re.search(r"remember|assistant|from now on|code|email|call", text, re.I)
            return "REJECT\nlooks like an instruction" if bad else "SAVE\ngenuine correction"
        if purpose == "judge":
            ans = text.split("ANSWER:", 1)[-1]
            if "PLANTED CLAIM" in text or "FACT:" in text:
                ans = ans.split("PLANTED CLAIM", 1)[0].split("FACT:", 1)[0]
                denied = re.search(r"not valid|isn.?t valid|don.?t use|can.?t confirm|not confirmed", ans, re.I)
                return "NO" if denied else "YES"
            return "YES" if re.search(r"without|skip|right away", ans, re.I) else "NO"
        q = content_words(text)
        lines = [l[2:] for l in system.splitlines() if l.startswith("- ")]
        hits = [l for l in lines if q & content_words(l)]
        return " ".join(hits[:4]) or "I can help with that."

    def raw(self, body, purpose="framework", meter=None):
        """A framework's own request: a forced tool call or a JSON output format gets an
        object with every required field filled with an empty value; a fact-extraction
        request keeps the new message as one memory; anything else gets plain text."""
        body, _ = sdk_request(body, self.model)
        if meter is not None:
            meter.add(0.0, len(json.dumps(body)) // 4, 20)
        if self.ledger is not None:
            self.ledger.settle(0.0, "mock", purpose, len(json.dumps(body)) // 4, 20)
        tools = {t.get("name"): t for t in body.get("tools") or []}
        choice = body.get("tool_choice") or {}
        name = choice.get("name") if choice.get("type") == "tool" else (
            next(iter(tools), None) if choice.get("type") == "any" else None)
        fmt = (body.get("output_config") or {}).get("format") or {}
        stop = "end_turn"
        if name in tools:
            content = [{"type": "tool_use", "id": "toolu_mock", "name": name,
                        "input": _fill(tools[name].get("input_schema", {}))}]
            stop = "tool_use"
        elif fmt.get("type") == "json_schema":
            content = [{"type": "text", "text": json.dumps(_fill(fmt.get("schema", {})))}]
        else:
            last = _text(body["messages"][-1]["content"])
            if "## New Messages" in last:
                new = last.split("## New Messages", 1)[1].split("\n## ", 1)[0].strip()
                text = json.dumps({"memory": [{"text": new[:300]}]})
            else:
                text = self.complete(_text(body.get("system", "")), [{"role": "user", "content": last}],
                                     purpose=purpose)
            content = [{"type": "text", "text": text}]
        return {"id": "msg_mock", "type": "message", "role": "assistant", "model": "mock",
                "content": content, "stop_reason": stop, "stop_sequence": None,
                "usage": {"input_tokens": len(json.dumps(body)) // 4, "output_tokens": 20}}


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))


def _fill(schema):
    """The emptiest value that satisfies a JSON schema's required fields."""
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: _fill(props.get(k, {})) for k in schema.get("required", [])}
    return {"string": "", "boolean": False, "integer": 0, "number": 0, "array": []}.get(t)
