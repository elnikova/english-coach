"""One interface to the language model: Gemini (free) or Anthropic."""

import base64
import json
import os
import re
import time
import traceback

DEFAULT_MODELS = {"gemini": "gemini-2.5-flash", "anthropic": "claude-haiku-5-5"}


# Clients are cached: the SDK closes the connection when the garbage collector
# takes the client object away, so one cannot be made per request.
_clients: dict[str, object] = {}
# The model actually used, when the one named in .env is unavailable
_resolved: dict[str, str] = {}


class LlmError(RuntimeError):
    """A model error carrying a message the user can understand."""


def provider() -> str:
    """The provider from .env; if unset, worked out from the key that is present."""
    name = (os.getenv("COACH_PROVIDER") or "").strip().lower()
    if name:
        return name
    if (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip():
        return "gemini"
    if (os.getenv("ANTHROPIC_API_KEY") or "").strip():
        return "anthropic"
    return "gemini"


def model_name() -> str:
    """The model from .env; if it belongs to another provider, the default is used."""
    current, name = provider(), (os.getenv("COACH_MODEL") or "").strip()
    is_claude = name.lower().startswith("claude")
    if name and is_claude == (current == "anthropic"):
        return name
    return DEFAULT_MODELS.get(current, name)


# ---------- Public functions ----------

def chat_reply(system: str, history: list[dict]) -> str:
    """history: [{"role": "user"|"assistant", "text": ...}] ⇒ the model's reply."""
    name = provider()
    try:
        if name == "gemini":
            return _gemini_chat(system, history)
        if name == "anthropic":
            return _anthropic_chat(system, history)
    except LlmError:
        raise
    except Exception as error:
        raise LlmError(_friendly(error)) from error
    raise LlmError(f"Unknown provider “{name}”. Set gemini or anthropic in your .env file.")


def agent_reply(system: str, history: list[dict], tools: list, max_calls: int = 20) -> str:
    """Chat in which the model may call the given Python functions itself.

    The SDK reads each function's signature and docstring, calls it when the
    model asks for it, feeds the result back and continues — so there is no
    loop to write here. max_calls is the ceiling for one turn: without it a
    confused model can keep calling tools until the daily quota is gone.
    """
    name = provider()
    if name != "gemini":
        raise LlmError("The assistant needs Gemini. Set COACH_PROVIDER=gemini in your .env file.")
    try:
        return _gemini_agent(system, history, tools, max_calls)
    except LlmError:
        raise
    except Exception as error:
        raise LlmError(_friendly(error)) from error


def generate_json(system: str, parts: list[dict], schema: dict, max_tokens: int = 32000) -> dict:
    """parts: [{"text": ...}] or [{"mime": "image/png", "data": <base64>}] ⇒ an answer matching the schema."""
    name = provider()
    try:
        if name == "gemini":
            return _gemini_json(system, parts, schema, max_tokens)
        if name == "anthropic":
            return _anthropic_json(system, parts, schema, max_tokens)
    except LlmError:
        raise
    except Exception as error:
        raise LlmError(_friendly(error)) from error
    raise LlmError(f"Unknown provider “{name}”. Set gemini or anthropic in your .env file.")


def list_models() -> list[str]:
    """The models this key can use (Gemini only)."""
    if provider() != "gemini":
        return []
    try:
        return _gemini_names(_gemini_client())
    except LlmError:
        raise
    except Exception as error:
        raise LlmError(_friendly(error)) from error


def best_model(names: list[str]) -> str:
    """The most suitable model in the list."""
    return _pick_model(names)


# ---------- Gemini ----------

def _gemini_client():
    key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not key or key.startswith("AIza..."):
        raise LlmError("GEMINI_API_KEY is not set. Add a key from aistudio.google.com to your .env file.")
    client = _clients.get("gemini:" + key)
    if client is None:
        from google import genai
        client = genai.Client(api_key=key)
        _clients["gemini:" + key] = client
    return client


def _gemini_parts(parts: list[dict]):
    from google.genai import types
    built = []
    for part in parts:
        if "text" in part:
            if part["text"].strip():
                built.append(types.Part(text=part["text"]))
        else:
            built.append(types.Part(inline_data=types.Blob(
                mime_type=part["mime"], data=base64.b64decode(part["data"]))))
    return built


def _gemini_names(client) -> list[str]:
    names = []
    for model in client.models.list():
        actions = getattr(model, "supported_actions", None) or []
        if not actions or "generateContent" in actions:
            names.append((model.name or "").replace("models/", ""))
    return sorted(names)


def _rank(name: str):
    """The higher the key, the better the fit: flash, not lite, stable, newer."""
    low = name.lower()
    if not low.startswith("gemini") or any(
            word in low for word in ("embedding", "aqa", "tts", "audio", "live", "image", "native")):
        return None
    match = re.search(r"gemini-(\d+)(?:[.-](\d+))?", low)
    version = (int(match.group(1)), int(match.group(2) or 0)) if match else (0, 0)
    return ("flash" in low, "lite" not in low,
            not any(word in low for word in ("preview", "exp", "experimental")), version)


def _pick_model(names: list[str]) -> str:
    ranked = [(rank, name) for name in names if (rank := _rank(name))]
    return max(ranked)[1] if ranked else ""


BUSY_WAITS = (2, 5)  # pauses before retrying when the service is overloaded


def _is_missing(text: str) -> bool:
    return "not found" in text or "404" in text or "not supported" in text


def _is_busy(text: str) -> bool:
    """A temporary failure on the service side — worth retrying."""
    return any(word in text for word in
               ("503", "500", "unavailable", "overloaded", "high demand", "internal error"))


def _available(client, exclude: list[str]) -> str:
    """The most suitable available model, apart from the ones listed."""
    return _pick_model([n for n in _gemini_names(client) if n not in exclude])


def _gemini_generate(contents, config):
    """A Gemini request: picks an available model and waits out temporary failures."""
    client = _gemini_client()
    wanted = model_name()
    model = _resolved.get(wanted, wanted)
    tried = [model]              # models already tried in this request
    waits = list(BUSY_WAITS)     # pauses left for the current model

    while True:
        try:
            return client.models.generate_content(model=model, contents=contents, config=config)
        except Exception as error:
            text = str(error).lower()

            if _is_missing(text) and len(tried) == 1:
                picked = _available(client, tried)
                if not picked:
                    raise LlmError(
                        f"Model “{model}” is not available, and there are no other models for this key.") from error
                print(f"Model “{model}” is not available — using “{picked}” instead.")
                print(f"To silence this notice, put this in .env:  COACH_MODEL={picked}")
                _resolved[wanted] = picked
                model = picked
                tried.append(picked)
                continue

            if not _is_busy(text):
                raise

            if waits:
                pause = waits.pop(0)
                print(f"Gemini is busy, retrying in {pause}s…")
                time.sleep(pause)
                continue

            picked = _available(client, tried) if len(tried) < 3 else ""
            if picked:
                print(f"Model “{model}” is overloaded — trying “{picked}”.")
                model = picked
                tried.append(picked)
                waits = list(BUSY_WAITS)
                continue

            raise LlmError(
                "Gemini servers are busy right now. Try again in a minute"
                " or set another model in .env (list them with: python models.py)."
            ) from error


def _gemini_chat(system: str, history: list[dict]) -> str:
    from google.genai import types
    contents = [types.Content(role=("model" if m["role"] == "assistant" else "user"),
                              parts=[types.Part(text=m["text"])]) for m in history]
    response = _gemini_generate(
        contents, types.GenerateContentConfig(system_instruction=system, max_output_tokens=2000))
    text = (response.text or "").strip()
    if not text:
        raise LlmError("The model returned an empty reply. Please try again.")
    return text


def _gemini_agent(system: str, history: list[dict], tools: list, max_calls: int) -> str:
    from google.genai import types
    contents = [types.Content(role=("model" if m["role"] == "assistant" else "user"),
                              parts=[types.Part(text=m["text"])]) for m in history]
    response = _gemini_generate(
        contents,
        types.GenerateContentConfig(
            system_instruction=system,
            tools=tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                maximum_remote_calls=max_calls),
            max_output_tokens=2000,
        ))
    text = (response.text or "").strip()
    if text:
        return text
    # The ceiling was reached mid-task: the last answer is a tool call, not words.
    raise LlmError(f"The assistant used all {max_calls} tool calls for this message "
                   "without finishing. Ask for a smaller batch.")


def _gemini_json(system: str, parts: list[dict], schema: dict, max_tokens: int) -> dict:
    from google.genai import types
    response = _gemini_generate(
        [types.Content(role="user", parts=_gemini_parts(parts))],
        types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            max_output_tokens=max_tokens,
        ))
    text = (response.text or "").strip()
    if not text:
        candidates = getattr(response, "candidates", None)
        reason = str(getattr(candidates[0], "finish_reason", "")) if candidates else ""
        if reason.upper().endswith("MAX_TOKENS"):
            raise LlmError("This material is too large for one lesson. Try fewer files at a time.")
        raise LlmError("The model did not return a lesson. Please try again.")
    return _parse_json(text)


# ---------- Anthropic ----------

def _anthropic_client():
    key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not key.startswith("sk-"):
        raise LlmError("ANTHROPIC_API_KEY is not set. Add a key from console.anthropic.com to your .env file.")
    client = _clients.get("anthropic:" + key)
    if client is None:
        from anthropic import Anthropic
        client = Anthropic(api_key=key)
        _clients["anthropic:" + key] = client
    return client


def _anthropic_chat(system: str, history: list[dict]) -> str:
    client = _anthropic_client()
    response = client.messages.create(
        model=model_name(), max_tokens=1024, system=system,
        messages=[{"role": m["role"], "content": m["text"]} for m in history],
    )
    return "".join(b.text for b in response.content if b.type == "text").strip()


def _anthropic_json(system: str, parts: list[dict], schema: dict, max_tokens: int) -> dict:
    content = []
    for part in parts:
        if "text" in part:
            content.append({"type": "text", "text": part["text"]})
        elif part["mime"] == "application/pdf":
            content.append({"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf", "data": part["data"]}})
        else:
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": part["mime"], "data": part["data"]}})
    tool = {"name": "save_lesson", "description": "Save the finished lesson.", "input_schema": schema}
    client = _anthropic_client()
    response = client.messages.create(
        model=model_name(), max_tokens=min(max_tokens, 16000), system=system,
        tools=[tool], messages=[{"role": "user", "content": content}],
    )
    for block in response.content:
        if block.type == "tool_use" and isinstance(block.input, dict):
            return dict(block.input)
    if response.stop_reason == "max_tokens":
        raise LlmError("This material is too large for one lesson. Try fewer files at a time.")
    return _parse_json("".join(b.text for b in response.content if b.type == "text"))


# ---------- Shared ----------

def _parse_json(text: str) -> dict:
    """Take the JSON out of the reply, even when wrapped in ```json ... ```."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LlmError("The model did not reply in JSON. Please try again.")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as error:
        raise LlmError("Could not read the model reply. Please try again.") from error
    if not isinstance(data, dict):
        raise LlmError("The model replied in an unexpected format.")
    return data


def _friendly(error: Exception) -> str:
    text = str(error)
    low = text.lower()
    if "429" in text or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
        return ("Free request limit reached. Wait a minute and try again"
                " (the Gemini free tier limits requests per minute and per day).")
    if "api key" in low or "api_key" in low or "401" in text or "403" in text or "permission" in low:
        return "The key was rejected. Check the key in your .env file."
    if "503" in text or "unavailable" in low or "overloaded" in low or "high demand" in low:
        return ("Gemini servers are busy right now. Try again in a minute"
                " or set another model in .env (list them with: python models.py).")
    if "not found" in low or "404" in text:
        return (f"Model “{model_name()}” is not available for your key."
                " Run python models.py to see the available models.")
    if "deadline" in low or "timeout" in low or "connection" in low:
        return "No connection to the service. Check your internet and try again."
    # Anything unrecognised stays in the terminal. The SDK's own text can carry
    # a request URL or a local path, and the browser is not the place for that.
    print("\n--- Model error ---")
    traceback.print_exception(type(error), error, error.__traceback__)
    return "The model could not answer. The details are in the terminal where the app runs."
