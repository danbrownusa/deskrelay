"""deskrelay/edgar_seed.py and deskrelay/seed.py, checked offline.

No network: the story is read from the cached SEC EDGAR facts
(data/public/edgar_msft.json), and anything that would fetch is handed that same cached
record. No figure is written in this file; every number asserted here is one the cache
holds. When the cache is missing, fetch it once with
``~/deskrelay-venv/bin/python -m deskrelay.edgar_seed``.

Run from the repo root:  ~/deskrelay-venv/bin/python -m pytest -q tests/test_edgar_seed.py
"""

import asyncio
import copy
import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from deskrelay import edgar_seed, seed  # noqa: E402
from deskrelay.edgar_seed import EdgarError, Story  # noqa: E402
from deskrelay.store import Store, default_tickets  # noqa: E402

STORY = edgar_seed.load_story(live=False)
RECORD = edgar_seed.read_cache()
TOTAL, COMPONENT, WRONG = STORY.total_m, STORY.component_m, STORY.wrong_m


@pytest.fixture(autouse=True)
def keep_the_loaded_story():
    """Tests that point the module at another cache leave the real story loaded after."""
    before = edgar_seed._current
    yield
    edgar_seed._current = before


def refuse():
    raise OSError("no network in tests")


def companyfacts_from_cache():
    """An EDGAR companyfacts payload holding only the cached facts.

    Each fact is there twice: as first filed, and again as a later filing's comparative.
    """
    rows = []
    for fact in (STORY.total, STORY.component, STORY.prior):
        if fact is None:
            continue
        row = {key: fact[key] for key in ("start", "end", "val", "accn", "form", "filed")}
        rows.append(dict(row, accn="9999999999-99-999999", filed="2099-01-01"))
        rows.append(row)
    concept = {"label": STORY.concept_label, "units": {edgar_seed.UNIT: rows}}
    return {
        "entityName": STORY.entity_name,
        "facts": {edgar_seed.TAXONOMY: {edgar_seed.CONCEPT: concept}},
    }


# ------------------------------------------------------------------------- the facts


def test_the_story_is_a_form_10k_total_and_the_first_quarter_inside_it():
    assert (STORY.ticker, STORY.fiscal_year) == (edgar_seed.TICKER, edgar_seed.FISCAL_YEAR)
    assert STORY.concept == f"{edgar_seed.TAXONOMY}:{edgar_seed.CONCEPT}"
    assert (STORY.total["form"], STORY.component["form"]) == ("10-K", "10-Q")
    assert STORY.total["end"].startswith(str(edgar_seed.FISCAL_YEAR))
    assert STORY.component["start"] == STORY.total["start"]
    assert STORY.component["end"] < STORY.total["end"]
    assert 0 < COMPONENT < TOTAL
    assert STORY.core_m + COMPONENT == TOTAL
    assert WRONG == TOTAL + COMPONENT
    for fact in (STORY.total, STORY.component):
        assert re.fullmatch(r"\d{10}-\d{2}-\d{6}", fact["accn"])
        assert fact["filing_index_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
        assert fact["accn"] in fact["filing_index_url"]
    assert RECORD["fetched_at"] == STORY.fetched_at
    assert RECORD["sources"]["companyfacts"] == edgar_seed.COMPANYFACTS_URL


def test_capex_uses_the_contract_names_with_the_real_numbers():
    capex = STORY.capex()
    assert (capex["core_m"], capex["pilot_m"], capex["total_m"]) == (TOTAL - COMPONENT, COMPONENT, TOTAL)
    assert capex["pilot_label"] == STORY.component_label
    ticket = STORY.ticket_seed()
    assert (ticket["proposed_total_m"], ticket["reconciled_total_m"]) == (WRONG, TOTAL)
    assert STORY.company in ticket["title"] and ticket["id"] == edgar_seed.TICKET_ID


def test_build_record_picks_the_first_filing_of_each_period():
    record = edgar_seed.build_record(companyfacts_from_cache(), None, fetched_at=STORY.fetched_at)
    rebuilt = Story.from_record(record)
    assert (rebuilt.total_m, rebuilt.component_m, rebuilt.prior_m) == (TOTAL, COMPONENT, STORY.prior_m)
    assert rebuilt.total["accn"] == STORY.total["accn"]
    assert rebuilt.component["accn"] == STORY.component["accn"]
    assert rebuilt.total["filing_index_url"] == STORY.total["filing_index_url"]
    assert "filing_url" not in rebuilt.total  # no filing index given: only the index link


def test_build_record_links_the_primary_document_from_submissions():
    recent = {"accessionNumber": [STORY.total["accn"]], "primaryDocument": ["annual-report.htm"]}
    record = edgar_seed.build_record(companyfacts_from_cache(), {"filings": {"recent": recent}})
    assert record["total"]["filing_url"].endswith("/annual-report.htm")
    assert "filing_url" not in record["component"]


def test_missing_or_inconsistent_facts_are_an_error_never_a_guess():
    payload = companyfacts_from_cache()
    concept = payload["facts"][edgar_seed.TAXONOMY][edgar_seed.CONCEPT]
    concept["units"][edgar_seed.UNIT] = [
        row for row in concept["units"][edgar_seed.UNIT] if row["form"] != "10-Q"
    ]
    with pytest.raises(EdgarError):
        edgar_seed.build_record(payload)
    with pytest.raises(EdgarError):
        edgar_seed.build_record({"facts": {}})
    with pytest.raises(EdgarError):
        Story.from_record({"schema": edgar_seed.SCHEMA})

    outside = copy.deepcopy(RECORD)
    outside["component"]["start"] = "1999-01-01"  # no longer inside the fiscal year
    with pytest.raises(EdgarError):
        Story.from_record(outside)
    too_big = copy.deepcopy(RECORD)
    too_big["component"]["val"] = too_big["total"]["val"]  # not a part of the total
    with pytest.raises(EdgarError):
        Story.from_record(too_big)


# --------------------------------------------------------------------- the documents


def test_documents_carry_the_real_figures_and_their_filings():
    public = STORY.public_doc()
    needles = (
        f"${TOTAL:,} million", f"${COMPONENT:,} million", f"${STORY.core_m:,} million",
        STORY.total["accn"], STORY.component["accn"], STORY.concept,
        edgar_seed.COMPANYFACTS_URL, f"Source ID: {edgar_seed.PUBLIC_SOURCE_ID}",
    )
    for needle in needles:
        assert needle in public, needle
    assert f"${WRONG:,}" not in public  # the double count is the draft's, never the filing's

    draft = STORY.model_draft_doc()
    assert f"${WRONG:,} million" in draft and f"proposed_total_m = {WRONG}" in draft
    assert f"${TOTAL:,} million plus ${COMPONENT:,} million" in draft
    ticket = STORY.ticket_doc()
    assert edgar_seed.TICKET_ID in ticket and STORY.company in ticket
    assert "$" not in ticket  # the ticket page states no figure; the draft and the store do

    note = STORY.meridian_note_doc()
    assert edgar_seed.MERIDIAN_MARKER in note and f"${TOTAL:,} million" in note
    assert f"${WRONG:,}" not in note and "Northstar" not in note
    for other in (public, draft, ticket):
        assert edgar_seed.MERIDIAN_MARKER not in other and "Meridian" not in other


def test_sources_route_each_document_to_its_tenant():
    baseline = seed.sources(STORY)
    assert {source_id: dataset for _, dataset, source_id in baseline} == {
        edgar_seed.PUBLIC_SOURCE_ID: "public_filings",
        edgar_seed.TICKET_SOURCE_ID: "northstar_brain",
        edgar_seed.MODEL_DRAFT_SOURCE_ID: "northstar_brain",
        edgar_seed.MERIDIAN_NOTE_SOURCE_ID: "meridian_brain",
    }
    for text, dataset, source_id in baseline:
        assert (edgar_seed.MERIDIAN_MARKER in text) == (dataset == "meridian_brain")
        # The double count exists in one place only: Northstar's uncorrected model draft.
        assert (f"${WRONG:,}" in text) == (source_id == edgar_seed.MODEL_DRAFT_SOURCE_ID)


class RecordingGateway:
    """Stands in for MemoryGateway during a reseed: records what it was given."""

    def __init__(self):
        self.added = []
        self.forgotten = []

    async def forget_dataset(self, name):
        self.forgotten.append(name)
        return False

    async def add_source(self, text, dataset, source_id):
        self.added.append((text, dataset, source_id))

    async def cognify(self, datasets):
        return {name: "DATASET_PROCESSING_COMPLETED" for name in datasets}


def test_reseed_loads_the_story_documents_and_resets_the_ticket(tmp_path):
    store = Store(tmp_path / "deskrelay.sqlite", tickets=())
    assert store.get_ticket("R-17", "Northstar") is None  # nothing seeded without facts
    gateway = RecordingGateway()
    summary = asyncio.run(seed.reseed(gateway, store, live=False))

    assert gateway.added == list(seed.sources(STORY))
    assert all(isinstance(text, str) and text for text, _, _ in gateway.added)  # literal text
    assert set(seed.SEEDED_DATASETS) <= set(gateway.forgotten)
    assert summary["edgar"] == {
        "ticker": STORY.ticker, "fiscal_year": STORY.fiscal_year,
        "origin": "cache", "fetched_at": STORY.fetched_at,
    }
    assert summary["sources"] == [source_id for _, _, source_id in seed.sources(STORY)]

    ticket = store.get_ticket("R-17", "Northstar")
    assert (ticket["status"], ticket["proposed_total_m"]) == ("open", WRONG)
    assert "corrected_total_m" not in ticket
    assert store.ticket_row("R-17", "Northstar")["reconciled_total_m"] == TOTAL
    assert store.get_ticket("R-17", "Meridian") is None


# ---------------------------------------------------------------- cache and fallback


def test_a_failed_live_fetch_falls_back_to_the_cache(monkeypatch):
    monkeypatch.setattr(edgar_seed, "fetch_record", refuse)
    story = edgar_seed.load_story(live=True)
    assert (story.origin, story.total_m, story.component_m) == ("cache", TOTAL, COMPONENT)


def test_no_cache_and_no_network_is_an_error_and_seeds_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(edgar_seed, "fetch_record", refuse)
    monkeypatch.setattr(edgar_seed, "CACHE_FILE", tmp_path / "missing.json")
    edgar_seed.forget()
    with pytest.raises(EdgarError):
        edgar_seed.load_story(live=True)
    with pytest.raises(EdgarError):
        edgar_seed.load_story(live=False)
    assert edgar_seed.cached_story() is None
    assert default_tickets() == ()


def test_a_live_fetch_refreshes_the_cache_and_the_browser_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(edgar_seed, "fetch_record", lambda: copy.deepcopy(RECORD))
    monkeypatch.setattr(edgar_seed, "CACHE_FILE", tmp_path / "data" / "edgar.json")
    monkeypatch.setattr(edgar_seed, "STATIC_FILE", tmp_path / "static" / "story.json")
    story = edgar_seed.load_story(live=True)
    assert story.origin == "live"
    assert json.loads((tmp_path / "data" / "edgar.json").read_text(encoding="utf-8")) == RECORD
    browser = json.loads((tmp_path / "static" / "story.json").read_text(encoding="utf-8"))
    assert (browser["total_m"], browser["component_m"], browser["wrong_m"]) == (TOTAL, COMPONENT, WRONG)
    assert browser["ticket"]["proposed_total_m"] == WRONG


def test_the_committed_browser_copy_matches_the_cache():
    assert edgar_seed.STATIC_FILE.is_file(), (
        "static/edgar_story.json is missing: run python -m deskrelay.edgar_seed --offline"
    )
    browser = json.loads(edgar_seed.STATIC_FILE.read_text(encoding="utf-8"))
    assert browser == json.loads(json.dumps(STORY.summary()))


def test_user_agent_is_the_operators_and_no_contact_is_kept_in_the_code(monkeypatch):
    monkeypatch.setattr(edgar_seed, "read_env_file", lambda path: {})
    for name in edgar_seed.USER_AGENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    assert edgar_seed.user_agent() == edgar_seed.DEFAULT_USER_AGENT
    assert "@" not in edgar_seed.DEFAULT_USER_AGENT
    variable = edgar_seed.USER_AGENT_VARIABLES[0]
    assert variable == "DESKRELAY_SEC_USER_AGENT"
    monkeypatch.setenv(variable, "Example App admin@example.com")
    assert edgar_seed.user_agent() == "Example App admin@example.com"
    from_file = {variable: "Example App ops@example.com"}
    monkeypatch.setattr(edgar_seed, "read_env_file", lambda path: from_file)
    assert edgar_seed.user_agent() == "Example App ops@example.com"  # .env wins, as in config


# ------------------------------------------------------------------ money in free text


def test_amounts_are_recognised_in_the_notations_a_model_writes():
    written = (
        f"${TOTAL:,} million", f"${TOTAL:,}M", f"$ {TOTAL} mn",
        f"${TOTAL / 1000:.3f} billion", f"${TOTAL * 1_000_000:,}",
        f"{TOTAL:,} million dollars", f"USD {TOTAL / 1000:.3f} billion",
    )
    for text in written:
        assert edgar_seed.mentions(f"Total capex was {text}.", TOTAL), text
    assert not edgar_seed.mentions(f"${WRONG:,} million", TOTAL)
    assert not edgar_seed.mentions(f"${COMPONENT:,} million", TOTAL)
    assert not edgar_seed.mentions("no figure here", TOTAL)
    assert edgar_seed.amounts_m("$5 more") == [5 / 1_000_000]
    assert STORY.is_about(STORY.question) and STORY.is_about(f"{STORY.ticker} capex")
    assert not STORY.is_about("Who runs R-17?")


# ---------------------------------------------------------------------- the front end


def test_front_end_prompts_name_the_real_company_and_the_live_data_questions():
    page = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert f'data-prompt="{STORY.chip_question}"' in page
    assert f">{STORY.ticker}<" in page
    assert "What was NVIDIA's capex last fiscal year?" in page
    assert "Compare Apple's revenue and cash" in page
