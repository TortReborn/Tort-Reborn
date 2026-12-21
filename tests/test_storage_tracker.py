import datetime

from Tasks.storage_tracker import build_storage_embed


def _storage():
    return {
        "tomes": (12, 100),
        "emeralds": (4_000_000, 9_000_000),
        "aspects": (30, 200),
        "reporter": "Tester",
        "reported_at": datetime.datetime(2026, 12, 21, 12, 0, tzinfo=datetime.timezone.utc),
    }


def test_embed_lists_every_resource_with_percentage():
    fields = {field.name: field.value for field in build_storage_embed(_storage()).fields}

    assert fields["Tomes"] == "12 / 100 (12%)"
    assert fields["Emeralds"] == "4,000,000 / 9,000,000 (44%)"
    assert fields["Aspects"] == "30 / 200 (15%)"


def test_embed_credits_the_reporter_and_scan_time():
    fields = {field.name: field.value for field in build_storage_embed(_storage()).fields}

    assert fields["Last scan"] == "<t:1797854400:R> by Tester"


def test_embed_without_a_report_says_so():
    embed = build_storage_embed(None)

    assert embed.description == "No storage report yet."
    assert not embed.fields
