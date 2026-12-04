"""LLM 포트 → Anthropic API (fde 루트의 claude_headless.call). 모델 기본값은 Haiku (CLAUDE.md)."""
from claude_headless import call


class ClaudeLLM:
    def __init__(self, model=None):
        self.model = model     # None이면 call()의 기본값 (claude-haiku-5-5)

    def json(self, system, user, schema, on_text=None):
        kw = {"model": self.model} if self.model else {}
        if on_text:
            kw["on_text"] = on_text   # 스트리밍: 구조화 출력(JSON) 글자 조각이 오는 대로 넘긴다
        return call(system, user, schema=schema, **kw).structured
