from datetime import date

from wardata.extraction import base, validate
from wardata.provider import locate


def test_unique_quote():
    value = {"value": "Анна", "quote": "Анна", "field": "names", "modality": "reported"}
    for text, expected in [("🙂 Анна", ["Анна"]), ("Анна и Анна", []), ("Игорь", [])]:
        facts = locate({"facts": [value.copy()]}, text)
        assert validate(facts, text, date(2025, 5, 23))["names"] == expected
    parsed = base("23.05.2025 открылась выставка.", date(2025, 6, 1))
    assert parsed["events"][0]["dates"][0]["start"] == "2025-05-23"
