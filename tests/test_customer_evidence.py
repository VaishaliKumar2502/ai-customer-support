from decimal import Decimal

import pytest

from app.ai.customer_evidence import (
    confirmed_pressure_threshold,
    customer_records,
    explicit_age,
    explicit_parts,
    explicit_valve_completion,
    stated_combined_kg,
)
from app.ai.language import detected_language, effective_language


@pytest.mark.parametrize(
    "text,expected",
    [
        ("The combined weight is exactly 85 kg.", "85"),
        ("My body plus equipment weighs 84 kg in total.", "84"),
        ("The total load including gear is 134 kg.", "134"),
        ("Our total load is 85.01 kg.", "85.01"),
        ("Das Gesamtgewicht beträgt 110,5 kg.", "110.5"),
        ("I weigh 90 kg.", None),
        ("The combined weight is about 85 kg.", None),
        ("I weigh 80 kg and my gear weighs 5 kg.", None),
        ("The total load is 80 to 85 kg.", None),
        ("The combined weight is not 85 kg.", None),
        ("My combined weight is -5 kg.", None),
        ("My combined load is 0 kg.", None),
        ("If the combined weight is 85 kg.", None),
        ("My combined load is 85 lbs.", None),
        ("My total is 85 kg including gear.", "85"),
    ],
)
def test_bounded_combined_weight(text, expected):
    assert stated_combined_kg(text) == (
        Decimal(expected) if expected is not None else None
    )


@pytest.mark.parametrize(
    "text,age,expected",
    [
        ("It arrived 12 days ago.", 12, True),
        ("Delivery was 31 days ago.", 31, True),
        ("I received my board 3 weeks ago.", 21, True),
        ("I received my board 3 weeks ago.", 45, False),
        ("I checked the valve 12 days ago.", 12, False),
        ("It arrived about 30 days ago.", 30, False),
        ("It arrived 12 days ago. It arrived 31 days ago.", 12, False),
    ],
)
def test_delivery_age_is_not_arbitrary_numeric_match(text, age, expected):
    assert explicit_age(text, age) is expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("I did the valve check and tightened the valve.", True),
        ("I checked the valve with soapy water and tightened it.", True),
        ("I have not checked the valve.", False),
        ("If I checked the valve, would that help?", False),
        ("Please check the valve.", False),
        ("I performed the valve check. I did not check the valve.", False),
    ],
)
def test_valve_completion_not_a_keyword_mention(text, expected):
    assert explicit_valve_completion(text) is expected


@pytest.mark.parametrize(
    "text,parts,expected",
    [
        ("Panel 4 of my HP-S3 is cracked.", ["HP-S3-04"], True),
        (
            "Panels 4, 5 and 6 on my HP-S5 are damaged.",
            ["HP-S5-04", "HP-S5-05", "HP-S5-06"],
            True,
        ),
        ("Panels 4, 5 and 6 on my HP-S5 are damaged.", ["HP-S5-04"], False),
        ("HP-C4-07 is damaged.", ["HP-C4-07"], True),
        ("Panel 7 of my HP-S3 is cracked.", ["HP-S3-07"], False),
        ("Panel 4 on my HP-S3 or HP-S5.", ["HP-S3-04"], False),
    ],
)
def test_parts_match_model_and_numbers(text, parts, expected):
    assert explicit_parts(text, parts) is expected


def test_customer_catalog_excludes_support_and_subject():
    thread = "Subject: 99 kg\n\nCustomer (A <a@example.com>):\nFirst customer.\n\nHarbor & Pine support (s@example.com):\nOrder 123-1234567-1234567.\n\nCustomer (A <a@example.com>):\nSecond customer."
    assert customer_records(thread) == {
        "C1": "First customer.",
        "C2": "Second customer.",
    }


@pytest.mark.parametrize(
    "text,expected",
    [
        ("It still loses about 5 PSI a day.", True),
        ("It still loses 4 PSI in 24 hours.", True),
        ("It loses 2 PSI in 24 hours.", False),
        ("Inflate to 15 PSI.", False),
    ],
)
def test_pressure_threshold(text, expected):
    assert confirmed_pressure_threshold(text) is expected


def test_language_hint_uses_latest_customer_message_not_name_or_history():
    thread = "Subject: Test\n\nCustomer (A <a@example.com>):\nIch habe eine Frage zu meinem Board.\n\nHarbor & Pine support (s@example.com):\nBitte teilen Sie uns Ihre Frage mit.\n\nCustomer (A <a@example.com>):\nMy board is soft every morning. I think it has a leak."
    assert detected_language(thread) == "English"
    assert effective_language(thread, "German") == "English"
    assert (
        effective_language("Ich habe eine Frage zu meinem Board.", "English")
        == "German"
    )
    assert effective_language("HP-S3", "German") == "German"
    assert effective_language("My board is soft every morning.", "French") == "French"
