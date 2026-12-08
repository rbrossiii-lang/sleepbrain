"""
Plug-in AI Model Adapters for SleepBrain v4.
Supports local free open-source models (Qwen2.5 via llama-cpp-python) AND optional OpenAI API.
"""

import json
import os
import re
import urllib.request
from typing import Any, Dict, List


def extract_action(text: str, valid_actions: List[str]) -> str:
    """Cleanly extract a valid action string (e.g. 'B2' or 'op3') from an LLM reply."""
    # First check exact match of any valid action token
    for act in valid_actions:
        if re.search(rf"\b{re.escape(act)}\b", text):
            return act
    # Fallback: match bare integer index (e.g., '2' -> 'B2')
    nums = re.findall(r"\d+", text)
    if nums:
        idx = int(nums[0])
        if 0 <= idx < len(valid_actions):
            return valid_actions[idx]
    return valid_actions[0]


class LocalQwenAdapter:
    """Zero-API-key local open-source AI model adapter using llama-cpp-python."""

    def __init__(self, model_path: str, n_ctx: int = 1024, n_threads: int = 2):
        from llama_cpp import Llama
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )

    def __call__(self, prompt: str, ctx: Dict[str, Any]) -> str:
        valid = ctx.get("untested") or ["B0", "B1", "B2", "B3", "B4", "B5"]
        out = self.llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": "Reply with ONLY ONE action name from the allowed list (for example: B2). No extra words.",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=12,
            temperature=0.1,
        )
        txt = out["choices"][0]["message"]["content"].strip()
        return extract_action(txt, valid)


class OpenAIAdapter:
    """Optional cloud OpenAI API adapter (activates when OPENAI_API_KEY is set)."""

    def __init__(self, model: str = "gpt-4o-mini"):
        self.model = model
        self.api_key = os.environ.get("OPENAI_API_KEY")
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY environment variable is not set.")

    def __call__(self, prompt: str, ctx: Dict[str, Any]) -> str:
        valid = ctx.get("untested") or ["B0", "B1", "B2", "B3", "B4", "B5"]
        body = json.dumps({
            "model": self.model,
            "temperature": 0.1,
            "max_tokens": 12,
            "messages": [
                {"role": "system", "content": "Reply with ONLY ONE action name from the allowed list. No extra words."},
                {"role": "user", "content": prompt},
            ],
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=body,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
        txt = data["choices"][0]["message"]["content"].strip()
        return extract_action(txt, valid)
