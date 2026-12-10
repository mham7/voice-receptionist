"""Estimated cost per call minute, from the constants in config/pricing.yaml.

python -m voice.costs
"""

from pathlib import Path
from typing import Any

import yaml

PRICING = Path(__file__).resolve().parent.parent / "config" / "pricing.yaml"


def estimate_per_minute(pricing: dict[str, Any], stt: str, tts: str) -> dict[str, float]:
    use, llm = pricing["assumptions"], pricing["llm"]
    tokens_in = use["llm_requests_per_min"] * use["input_tokens_per_request"]
    tokens_out = use["llm_requests_per_min"] * use["output_tokens_per_request"]
    return {
        "Twilio (inbound + Media Streams)": sum(pricing["twilio"].values()),
        f"Speech-to-text ({stt})": pricing["stt"][stt]["per_min"],
        f"Text-to-speech ({tts})": (
            use["tts_chars_per_min"] / 1000 * pricing["tts"][tts]["per_1k_chars"]
        ),
        "LLM": (tokens_in * llm["input_per_1m_tokens"] + tokens_out * llm["output_per_1m_tokens"])
        / 1_000_000,
    }


def main() -> None:
    pricing = yaml.safe_load(PRICING.read_text(encoding="utf-8"))
    for stt in pricing["stt"]:
        for tts in pricing["tts"]:
            parts = estimate_per_minute(pricing, stt, tts)
            print(f"\nESTIMATE per call minute, {stt} + {tts} (USD)")
            for name, cost in parts.items():
                print(f"  {name:<36} ${cost:.4f}")
            print(f"  {'Total (estimate)':<36} ${sum(parts.values()):.4f}")
    print("\nBased on config/pricing.yaml. Excludes hosting, number rental and transfer legs.")


if __name__ == "__main__":
    main()
