"""Ordered, explicit model endpoints. No discovery of credentials from the working directory."""

import http.client
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_MODEL = "deepseek-flash"
API_VERSION = "2023-06-01"
DEEPSEEK = "https://api.deepseek.com"


class ApiError(RuntimeError):
    pass


def endpoints(model=None):
    """Additional services must name their own key variable. Never forward key.txt to a gateway."""
    model = model or os.getenv("GUV_RECORD_MODEL") or DEFAULT_MODEL
    raw = os.getenv("GUV_RECORD_ENDPOINTS")
    try:
        configs = json.loads(raw) if raw else [
            {"url": DEEPSEEK + "/anthropic", "dialect": "anthropic"},
            {"url": DEEPSEEK, "dialect": "openai"},
        ]
        if not isinstance(configs, list) or not configs:
            raise ValueError
        for item in configs:
            url = item["url"].rstrip("/")
            kind = item["dialect"]
            parts = urlsplit(url)
            if (kind not in ("anthropic", "openai") or parts.scheme != "https" or not parts.hostname
                    or parts.username or parts.query or parts.fragment):
                raise ValueError
            if "key_env" in item:
                key = os.getenv(item["key_env"], "")
            elif url in (DEEPSEEK, DEEPSEEK + "/anthropic"):
                key = os.getenv("DEEPSEEK_API_KEY", "")
                keyfile = Path(__file__).resolve().parents[3] / "key.txt"
                if keyfile.is_file():
                    key = keyfile.read_text("utf-8-sig").strip()
            else:
                raise ValueError
            yield dict(base_url=url, dialect=kind, api_key=key, model=item.get("model") or model)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, IndexError):
        raise ApiError("请检查 GUV_RECORD_ENDPOINTS 配置和密钥文件。") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _post(url, body, headers, timeout):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as reply:
            return json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ApiError(f"HTTP {exc.code}") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise ApiError("连接超时或响应格式错误") from None


def _request(config, messages, system, max_tokens, timeout):
    base, key = config["base_url"], config["api_key"]
    if not key:
        raise ApiError("缺少密钥")
    headers = {"Content-Type": "application/json"}
    body = dict(model=config["model"], max_tokens=max_tokens, messages=messages)
    if urlsplit(base).hostname == "api.deepseek.com":
        body["thinking"] = {"type": "disabled"}
    if config["dialect"] == "openai":
        headers["Authorization"] = "Bearer " + key
        if system:
            body["messages"] = [dict(role="system", content=system), *messages]
        suffix = "/chat/completions" if base.endswith("/v1") else "/v1/chat/completions"
        payload = _post(base + suffix, body, headers, timeout)
        return payload["choices"][0]["message"]["content"]
    headers.update({"x-api-key": key, "anthropic-version": API_VERSION})
    if system:
        body["system"] = system
    suffix = "/messages" if base.endswith("/v1") else "/v1/messages"
    payload = _post(base + suffix, body, headers, timeout)
    return "".join(b["text"] for b in payload["content"] if b.get("type") == "text")


def send(messages, system=None, model=None, max_tokens=4000, timeout=40, *, verify=False):
    if any(not isinstance(m.get("content"), str) for m in messages):
        raise ApiError("仅支持提取后的文字，请手工填写或提供可读的 PDF。")
    failures = []
    for config in endpoints(model):
        try:
            reply = _request(config, messages, system, max_tokens, timeout)
            # Require a complete structured reply before accepting an endpoint.
            raw = reply.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1].removeprefix("json").strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            if verify:
                if not any(k in data for k in ("corrections", "missed", "suspect")):
                    raise ValueError
                if any(not isinstance(data.get(k, []), list) for k in ("corrections", "missed", "suspect")):
                    raise ValueError
            elif not (isinstance(data.get("values"), dict) and isinstance(data.get("evidence", {}), dict)
                      and isinstance(data.get("ambiguities", []), list)):
                raise ValueError
            return raw
        except (ApiError, ValueError, KeyError, TypeError, AttributeError, IndexError, OSError) as exc:
            message = str(exc) if isinstance(exc, ApiError) else "返回结构不完整"
            failures.append(f"{urlsplit(config['base_url']).hostname} ({config['dialect']}) {message}")
    raise ApiError("；".join(failures))


def parse_json(text):
    """从回答里取第一段 JSON。模型偶尔会带说明、代码围栏、尾逗号或写到一半断掉。"""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    if start < 0:
        raise ValueError("回答里没有 JSON 对象")
    body = re.sub(r",(\s*[}\]])", r"\1", text[start:])
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(body)
        return value
    except ValueError as exc:
        return _salvage(body, decoder, getattr(exc, "pos", len(body)))


def _salvage(body, decoder, pos):
    """回答里的 JSON 断了或缺逗号时，尽量把报错之前已经填好的字段捞回来。"""
    cuts = [body[:pos]]
    edge = pos
    while True:
        edge = body.rfind("}", 0, edge)
        if edge < 0:
            break
        cuts.append(body[: edge + 1])
    for cut in cuts:
        for candidate in (cut, _balance(cut)):
            try:
                value, _ = decoder.raw_decode(candidate)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    raise ValueError("回答里的 JSON 无法解析")


def _balance(text):
    """补齐断掉处缺失的引号和括号。"""
    stack = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if stack:
                stack.pop()
    if in_string:
        text += '"'
    for char in reversed(stack):
        text += "}" if char == "{" else "]"
    return text
