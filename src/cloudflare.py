"""Workers AI over REST, with every call counted in neurons."""
import json

CLEF = "@cf/cloudflare/clef"
LLAMA = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
RATES = {CLEF: (21818, 0), LLAMA: (26668, 204805)}  # neurons per million input, output tokens

class CfError(Exception):
    def __init__(self, message, status=None, json_mode=False):
        super().__init__(message)
        self.status, self.json_mode = status, json_mode

class Cloudflare:
    def __init__(self, db, token, account, transport):
        self.db, self.token, self.account, self.transport = db, token, account, transport

    def run(self, model, payload, holdback=0):
        if model not in RATES:
            raise CfError(f"model not allowed: {model}")
        body = json.dumps(payload).encode()
        rate_in, rate_out = RATES[model]
        estimate = (len(body) / 3 * rate_in + payload.get("max_tokens", 0) * rate_out) / 1_000_000
        row = self.db.reserve("neurons", estimate, model, holdback)
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.account}/ai/run/{model}"
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        try:
            status, _, raw = self.transport("POST", url, headers, body, 120)
        except (TimeoutError, ConnectionError) as e:
            raise CfError(f"no answer ({type(e).__name__})") from e
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = {}
        if status != 200 or not answer.get("success"):
            if status in (400, 401, 403, 404) and b"JSON Mode" not in raw:
                self.db.settle(row, 0)  # refused before the model ran
            raise CfError(f"HTTP {status}", status, b"JSON Mode" in raw)  # the body is never logged
        result = answer.get("result") or {}
        usage = result.get("usage") or {}
        used = usage.get("neurons")
        if used is None:
            tokens_in = usage.get("input_tokens", usage.get("prompt_tokens"))
            if tokens_in is not None:
                tokens_out = usage.get("completion_tokens", usage.get("output_tokens", 0))
                used = (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000
        if used is not None:
            self.db.settle(row, used)
        return result
