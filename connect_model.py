#!/usr/bin/env python3
"""Save a model key for Context Studio without showing it, then test it.

Usage: python3 connect_model.py
Writes .env.local (owner-only) next to this file. The key is never printed.
"""
import getpass
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(HERE, ".env.local")
DEFAULT_MODEL = "claude-haiku-5-5"


def ssl_context():
    ctx = ssl.create_default_context()
    if os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations(cafile="/etc/ssl/cert.pem")
    return ctx


def test_call(key, model):
    body = json.dumps({
        "model": model,
        "max_tokens": 20,
        "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl_context()) as resp:
            json.load(resp)
        return True, "The model answered."
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            return False, "The key was rejected. Check that you copied the whole key."
        if err.code == 404:
            return False, f"The model name '{model}' was not found."
        return False, f"The service returned an error ({err.code})."
    except Exception as err:  # network, TLS
        return False, f"Could not reach the service ({type(err).__name__})."


def main():
    print("Connect a Claude model to Context Studio.")
    print("Paste your Anthropic API key and press Return. Nothing will show as you paste.")
    key = getpass.getpass("API key: ").strip()
    if not key:
        print("No key entered. Nothing was saved.")
        return 1
    model = input(f"Model name [{DEFAULT_MODEL}]: ").strip() or DEFAULT_MODEL
    ok, message = test_call(key, model)
    print(message)
    if not ok:
        print("Nothing was saved.")
        return 1
    fd = os.open(ENV_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("CS_LLM_PROVIDER=anthropic\n")
        handle.write(f"CS_LLM_API_KEY={key}\n")
        handle.write(f"CS_LLM_MODEL={model}\n")
    os.chmod(ENV_PATH, 0o600)
    print("Saved. Context Studio will use this model the next time it starts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
