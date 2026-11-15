"""Model client: native Anthropic or OpenAI-compatible. Config only from environment or .env.local; secrets are never returned."""
import json
import os
import ssl
import urllib.error
import urllib.request

from .store import ROOT

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    def __init__(self, message, code="model_error"):
        super().__init__(message)
        self.code = code


def env_path():
    return os.path.join(ROOT, ".env.local")


def _load_env_file():
    out = {}
    p = env_path()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def config():
    env = _load_env_file()
    g = lambda k: os.environ.get(k) or env.get(k) or ""
    key = g("CS_LLM_API_KEY")
    provider = g("CS_LLM_PROVIDER").lower() or ("anthropic" if key.startswith("sk-ant") else "openai")
    model = g("CS_LLM_MODEL") or (DEFAULT_ANTHROPIC_MODEL if provider == "anthropic" else "")
    return {"provider": provider, "endpoint": g("CS_LLM_ENDPOINT").rstrip("/"), "key": key, "model": model}


def ssl_context():
    ctx = ssl.create_default_context()  # verification stays on
    for cafile in ("/etc/ssl/cert.pem",):
        if os.path.exists(cafile):
            try:
                ctx.load_verify_locations(cafile=cafile)
            except (ssl.SSLError, OSError):
                pass
    return ctx


class ChatModel:
    """Real model client. Any object with .name and .chat(messages, temperature) can stand in (tests only)."""

    def __init__(self, provider, endpoint, key, model, timeout=90):
        self.provider, self.endpoint, self._key, self.name, self.timeout = provider, endpoint, key, model, timeout

    def sampling(self):
        """The sampling settings actually sent on the most recent calls (a model that rejects `temperature` gets none)."""
        omitted = bool(getattr(self, "_no_temperature", False))
        return {"model": self.name, "provider": self.provider, "temperature_requested": getattr(self, "_requested_temperature", None),
                "temperature_used": None if omitted else getattr(self, "_requested_temperature", None),
                "temperature_omitted": omitted, "max_tokens": getattr(self, "_max_tokens", None)}

    def _post(self, url, body, headers):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ssl_context()) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise LLMError("The model service did not accept the key.", "model_auth_failed")
            try:
                detail = e.read().decode("utf-8", "replace")[:400]
            except Exception:
                detail = ""
            err = LLMError("The model service returned an error (HTTP %s)." % e.code, "model_error")
            err.detail = detail
            raise err
        except (urllib.error.URLError, TimeoutError, OSError):
            raise LLMError("The model service could not be reached.", "model_unreachable")
        except ValueError:
            raise LLMError("The model service sent an answer in an unexpected format.", "model_error")

    def chat(self, messages, temperature=0.0, max_tokens=2048):
        self._requested_temperature, self._max_tokens = temperature, max_tokens
        if self.provider == "anthropic":
            system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
            msgs = [m for m in messages if m["role"] != "system"]
            body = {"model": self.name, "max_tokens": max_tokens, "messages": msgs}
            if not getattr(self, "_no_temperature", False):
                body["temperature"] = temperature
            if system:
                body["system"] = system
            hdr = {"x-api-key": self._key, "anthropic-version": "2023-06-01"}
            try:
                data = self._post(self.endpoint or ANTHROPIC_URL, body, hdr)
            except LLMError as e:
                # some newer models no longer accept a temperature setting; retry once without it
                if "temperature" in getattr(e, "detail", "") and "temperature" in body:
                    self._no_temperature = True
                    body.pop("temperature")
                    data = self._post(self.endpoint or ANTHROPIC_URL, body, hdr)
                else:
                    raise
            try:
                return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
            except (KeyError, TypeError):
                raise LLMError("The model service sent an answer in an unexpected format.", "model_error")
        url = self.endpoint if self.endpoint.endswith("/chat/completions") else self.endpoint + "/chat/completions"
        headers = {"Authorization": "Bearer " + self._key} if self._key else {}
        data = self._post(url, {"model": self.name, "messages": messages, "temperature": temperature}, headers)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError("The model service sent an answer in an unexpected format.", "model_error")


def get_model():
    c = config()
    if c["provider"] == "anthropic":
        if c["key"]:
            return ChatModel("anthropic", c["endpoint"], c["key"], c["model"])
        return None
    if c["endpoint"] and c["model"]:
        return ChatModel("openai", c["endpoint"], c["key"], c["model"])
    return None


def info():
    m = get_model()
    return {"configured": bool(m), "model": m.name if m else None}
