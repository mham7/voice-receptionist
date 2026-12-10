"""Split a token stream into sentences so TTS can start before the model finishes."""

import re

_END = re.compile(r"[.!?]+[\"')\]]*\s+")
_ABBREVIATIONS = ("mr.", "mrs.", "ms.", "dr.", "st.", "e.g.", "i.e.", "a.m.", "p.m.")


class SentenceBuffer:
    def __init__(self) -> None:
        self.text = ""

    def feed(self, delta: str) -> list[str]:
        self.text += delta
        out: list[str] = []
        start = 0
        for match in _END.finditer(self.text):
            candidate = self.text[start : match.end()].strip()
            if candidate.lower().endswith(_ABBREVIATIONS):
                continue
            out.append(candidate)
            start = match.end()
        self.text = self.text[start:]
        return out

    def flush(self) -> list[str]:
        rest, self.text = self.text.strip(), ""
        return [rest] if rest else []
