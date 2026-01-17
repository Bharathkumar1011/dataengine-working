import os
from typing import List, Dict, Optional
from groq import Groq

class LLMClient:
    def __init__(self, model: Optional[str] = None):
        self.model = (model or os.getenv("GROQ_MODEL", "")).strip()
        if not self.model:
            raise ValueError("Set GROQ_MODEL in env or pass model=...")

        # Groq() reads GROQ_API_KEY from env
        self.client = Groq()

    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.0,
        max_tokens: int = 1024,
        force_json: bool = True,
    ) -> str:
        kwargs = {}
        if force_json:
            # ✅ This forces the model to output a JSON object (no ``` fences)
            kwargs["response_format"] = {"type": "json_object"}

        completion = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=max_tokens,
            top_p=1,
            stream=False,
            **kwargs,
        )
        return completion.choices[0].message.content
