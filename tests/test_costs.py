import yaml

from voice.costs import PRICING, estimate_per_minute


def test_estimate_uses_the_price_constants():
    pricing = yaml.safe_load(PRICING.read_text(encoding="utf-8"))
    before = estimate_per_minute(pricing, "deepgram", "openai")
    pricing["stt"]["deepgram"]["per_min"] += 1
    after = estimate_per_minute(pricing, "deepgram", "openai")
    assert sum(after.values()) - sum(before.values()) == 1
    assert 0 < sum(before.values()) < 1
