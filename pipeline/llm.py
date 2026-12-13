"""Talking to the LLM.

The rest of the pipeline only calls `get_provider().ask(prompt, comment)` and
gets back a dict. Which LLM answers is decided by environment variables, so
you can switch models without touching the code:

    LLM_PROVIDER=ollama   (default)  -> local Ollama, model LLM_MODEL (default qwen2.5:3b)
    LLM_PROVIDER=openai              -> any OpenAI-compatible server: OpenAI, Gemini's
                                        OpenAI endpoint, llama.cpp / LM Studio on
                                        localhost:8080, ... (set OPENAI_BASE_URL,
                                        OPENAI_API_KEY, LLM_MODEL)
"""
import json
import os
import urllib.request

# JSON schema for the answer. Ollama uses it to force valid JSON with only
# the allowed values ("structured outputs"), which removes most parsing errors.
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "symptom_words": {"type": "string"},
        "side_effect_flag": {"type": "boolean"},
        "topic": {"type": "string", "enum": ["effect", "side_effect", "price_availability",
                                             "usage_question", "other", "spam"]},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
        "reason": {"type": "string"},
    },
    "required": ["symptom_words", "side_effect_flag", "topic", "sentiment", "reason"],
}


def _post_json(url, payload, headers=None, timeout=120):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


class OllamaProvider:
    def __init__(self):
        self.url = os.getenv("OLLAMA_URL", "http://localhost:11434")
        self.model = os.getenv("LLM_MODEL", "qwen2.5:3b")

    def ask(self, system_prompt, comment):
        data = _post_json(f"{self.url}/api/chat", {
            "model": self.model,
            "stream": False,
            "format": ANSWER_SCHEMA,
            "options": {"temperature": 0},     # same input -> same answer
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Comment: {comment}"},
            ],
        })
        return json.loads(data["message"]["content"])


class OpenAICompatibleProvider:
    def __init__(self):
        self.url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.key = os.getenv("OPENAI_API_KEY", "none")
        self.model = os.getenv("LLM_MODEL", "gpt-4o-mini")

    def ask(self, system_prompt, comment):
        data = _post_json(f"{self.url}/chat/completions", {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Comment: {comment}"},
            ],
        }, headers={"Authorization": f"Bearer {self.key}"})
        return json.loads(data["choices"][0]["message"]["content"])


def get_provider():
    name = os.getenv("LLM_PROVIDER", "ollama").lower()
    if name == "ollama":
        return OllamaProvider()
    if name == "openai":
        return OpenAICompatibleProvider()
    raise ValueError(f"Unknown LLM_PROVIDER: {name}")
