from decimal import Decimal

# USD per million tokens. Store the rates actually applied on each call.
RATES = {
    "gpt-realtime-2.1": {
        "text_in": "4",
        "audio_in": "32",
        "cached": "0.40",
        "text_out": "24",
        "audio_out": "64",
    }
}


def price(model, usage):
    rates = RATES.get(model)
    if not usage or not rates:
        return None
    try:
        i, o = usage["input_token_details"], usage["output_token_details"]
        cached = i["cached_tokens"]
        audio_cached = i["cached_tokens_details"]["audio_tokens"] if cached else 0
        counts = {
            "text_in": i["text_tokens"] - cached + audio_cached,
            "audio_in": i["audio_tokens"] - audio_cached,
            "cached": cached,
            "text_out": o["text_tokens"],
            "audio_out": o["audio_tokens"],
        }
        if min(counts.values()) < 0 or sum(counts.values()) != usage["total_tokens"]:
            return None
        return sum(Decimal(rates[k]) * n for k, n in counts.items()) / 1000000
    except (TypeError, KeyError):
        return None
