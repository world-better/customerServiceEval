from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict
from urllib import error, parse, request
from rag.query_rag import retrieve_context


# 工程边界：
# 这个脚本只负责 4 件事：解析输入、做 RAG 检索、调用模型、返回 JSON。
def _extract_ticket_from_prompt(prompt: str) -> str:
    """
    Extract the ticket text from a rendered prompt.
    We primarily look for a 'Ticket:' section and take everything after it.
    """
    m = re.search(r"(?im)^\s*Ticket:\s*\r?\n", prompt)
    if not m:
        return prompt.strip()
    ticket = prompt[m.end() :].strip()
    return ticket


def _extract_body(stdin_text: str) -> str:
    """
    promptfoo python provider may pass either:
    - rendered prompt text (we extract the Ticket: section)
    - JSON (we try common shapes and fall back to raw)
    """
    text = stdin_text.strip()
    if not text:
        return ""
    if not text.startswith("{") and not text.startswith("["):
        return _extract_ticket_from_prompt(text)

    try:
        payload = json.loads(text)
    except Exception:
        return _extract_ticket_from_prompt(text)

    # Common shapes we support:
    # 1) {"vars":{"body":"..."}} (promptfoo tests)
    # 2) {"body":"..."}
    # 3) {"prompt":"..."}
    if isinstance(payload, dict):
        if isinstance(payload.get("vars"), dict) and isinstance(payload["vars"].get("body"), str):
            return payload["vars"]["body"]
        if isinstance(payload.get("body"), str):
            return payload["body"]
        if isinstance(payload.get("prompt"), str):
            return _extract_ticket_from_prompt(payload["prompt"])

    return text


# 这里约定 prompt 模板可以显式提供 {{context}} 占位符。
def _inject_context(rendered_prompt: str, context: str) -> str:
    # Preferred: explicit placeholder
    if "{{context}}" in rendered_prompt:
        return rendered_prompt.replace("{{context}}", context)
    # Fallback: append context in a clearly labeled section
    return rendered_prompt.rstrip() + "\n\nDocumentation:\n" + context + "\n"


# 这里保留最小限度的输出清洗，只负责把模型文本收敛成 JSON 对象。
def _coerce_output_to_json(text: str) -> Dict[str, Any]:
    t = text.strip()
    # Remove ```json fences if present
    if t.startswith("```"):
        t = t.strip("`")
        t = t.replace("json", "", 1).strip()
    # Try to find the first JSON object substring
    if not t.startswith("{"):
        start = t.find("{")
        end = t.rfind("}")
        if start != -1 and end != -1 and end > start:
            t = t[start : end + 1]
    return json.loads(t)


# OpenAI 和 Gemini 分开封装，目的是把“模型调用”与“RAG 编排”解耦。
# 后续如果扩 provider，只需要新增一个调用函数并在 pipeline 里接入。
def _call_openai(prompt: str, model: str | None = None) -> str:
    from openai import OpenAI

    model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
    client = OpenAI()
    resp = client.responses.create(model=model, input=prompt)
    return resp.output_text


def _call_openrouter(prompt: str, model: str | None = None) -> str:
    from openai import OpenAI

    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is required for llmProvider=openrouter")

    model = model or os.environ.get("LLM_MODEL", "google/gemini-2.5-flash")
    client = OpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
    )
    resp = client.responses.create(model=model, input=prompt)
    return resp.output_text


def _call_gemini(prompt: str, model: str | None = None) -> str:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY/GOOGLE_API_KEY is required for LLM_PROVIDER=gemini")

    model_name = model or os.environ.get("LLM_MODEL", "gemini-1.5-flash")
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent?key={parse.quote(api_key)}"
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                ]
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    req = request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini API error: {exc.code} {details}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"Gemini network error: {exc}") from exc

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini response missing candidates: {data}")
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    text_parts = [p.get("text", "") for p in parts if isinstance(p, dict)]
    text = "".join(text_parts).strip()
    if not text:
        raise RuntimeError(f"Gemini response missing text: {data}")
    return text


# promptfoo 的 provider 配置先在这里收敛成统一结构。
# 这样外部配置格式变化时，只需要改这一层，而不用动后面的执行逻辑。
def _apply_promptfoo_config(options: Any) -> dict[str, str]:
    """
    Read official-style promptfoo python provider config fields.
    Expected shape:
      options.config.llmProvider
      options.config.llmModel
    """
    if not isinstance(options, dict):
        return {}
    config = options.get("config")
    if not isinstance(config, dict):
        return {}

    result: dict[str, str] = {}
    llm_provider = config.get("llmProvider")
    llm_model = config.get("llmModel")
    if isinstance(llm_provider, str):
        result["llmProvider"] = llm_provider.strip().lower()
    if isinstance(llm_model, str):
        result["llmModel"] = llm_model.strip()
    return result


def _pick_llm_provider() -> str:
    return os.environ.get("LLM_PROVIDER", "openai").strip().lower()


# 单一执行入口：
# 不管是 promptfoo 的 call_api，还是命令行 main，最终都走这一条 pipeline。
# 这样可以避免两套逻辑长期漂移，减少“一个入口修了、另一个没修”的工程问题。
def _run_pipeline(prompt: str, provider: str, model: str | None = None) -> Dict[str, Any]:
    ticket = _extract_ticket_from_prompt(prompt)
    rag_context = retrieve_context(ticket)
    final_prompt = _inject_context(rendered_prompt=prompt, context=rag_context)

    if provider == "google":
        out_text = _call_gemini(final_prompt, model=model)
    elif provider == "openrouter":
        out_text = _call_openrouter(final_prompt, model=model)
    else:
        out_text = _call_openai(final_prompt, model=model)

    return _coerce_output_to_json(out_text)


def call_api(prompt: str, options: Any = None, context: Any = None) -> Dict[str, Any]:
    """
    promptfoo python provider entrypoint.
    - prompt: rendered prompt string
    - options: provider config (includes env)
    - context: test case context (unused; reserved for future)
    Returns: dict with 'output' string.
    """
    provider_config = _apply_promptfoo_config(options)
    provider = provider_config.get("llmProvider", "openai")
    model = provider_config.get("llmModel")
    obj = _run_pipeline(prompt=prompt, provider=provider, model=model)
    return {"output": json.dumps(obj, ensure_ascii=False)}


# main 保留给命令行和本地调试使用。
# 它不再维护独立流程，而是复用同一条 pipeline，保证线上线下行为一致。
def main() -> None:
    stdin_text = sys.stdin.read()
    ticket = _extract_body(stdin_text)
    prompt = stdin_text.strip() or f"Ticket:\n{ticket}\n"
    provider = _pick_llm_provider()
    model = os.environ.get("LLM_MODEL")
    obj = _run_pipeline(prompt=prompt, provider=provider, model=model)
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))


if __name__ == "__main__":
    main()
