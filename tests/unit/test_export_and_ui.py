"""Excel export and the Streamlit pages, against a seeded store. No network, no LLM."""

from __future__ import annotations

from pathlib import Path

import pytest
from factories import seed_store
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from opportunity_crew.controllers.run_controller import ROOT, RunPaths, export_excel
from opportunity_crew.services import views
from opportunity_crew.services.store import Store


@pytest.fixture
def seeded(tmp_path: Path, monkeypatch) -> tuple[RunPaths, dict[str, int]]:
    db = tmp_path / "crew.sqlite"
    ids = seed_store(db, tmp_path / "outputs")
    monkeypatch.setenv("OPPORTUNITY_CREW_DB", str(db))
    for var in ("PROFILE", "CANDIDATE", "LLM"):
        monkeypatch.delenv(f"OPPORTUNITY_CREW_{var}", raising=False)
    return RunPaths.for_files(db=db), ids


# Views and export ---------------------------------------------------------------------------


def test_rows_list_live_records_only(seeded) -> None:
    paths, ids = seeded
    with Store(paths.db) as store:
        postings = views.posting_rows(store)
        assert [r["id"] for r in postings] == [ids["ready"], ids["new"]]  # closed one left out
        assert postings[0]["fit"] == 72 and postings[0]["documents"].endswith("docs-1")
        assert views.recruiter_rows(store)[0]["drafts"] == 1
        assert views.package_rows(store)[0]["alerts"].startswith("Must learn Salesforce")
        assert views.run_rows(store)[0]["problems"] == 1


def test_export_is_plain_text_and_read_only(seeded) -> None:
    paths, _ = seeded
    path = export_excel(paths)
    assert path == paths.workbook and path.is_file()
    assert not list(path.parent.glob(".*.part"))  # written atomically
    wb = load_workbook(path)
    assert wb.sheetnames == ["About", "Opportunities", "Recruiters", "Documents", "Run log"]
    assert "not read back" in str(wb["About"]["A4"].value)
    ws = wb["Opportunities"]
    header = [c.value for c in ws[1]]
    titles = [row[header.index("title")] for row in ws.iter_rows(min_row=2, values_only=True)]
    assert "Old Role" not in titles
    planted = next(c for row in ws.iter_rows(min_row=2) for c in row if "HYPERLINK" in str(c.value))
    assert planted.data_type == "s"  # stays text: never a formula
    assert wb["Recruiters"].max_row == 2 and wb["Documents"].max_row == 2


def test_export_of_an_empty_store(tmp_path: Path) -> None:
    db = tmp_path / "crew.sqlite"
    Store(db).close()
    path = export_excel(RunPaths.for_files(db=db))
    assert load_workbook(path)["Opportunities"].max_row == 1  # header only


# Streamlit pages ----------------------------------------------------------------------------


def page(name: str) -> AppTest:
    def script(page_name: str) -> None:
        from opportunity_crew.ui import pages

        getattr(pages, page_name)()

    return AppTest.from_function(script, args=(name,), default_timeout=30)


def test_opportunities_page_shortlists_through_the_gate(seeded) -> None:
    _, ids = seeded
    at = page("opportunities_page").run()
    assert not at.exception
    assert at.title[0].value == "Opportunities"
    at.multiselect(key="postings").select(ids["new"])
    at.selectbox(key="posting_target").select("shortlisted").run()  # enables Apply
    at.button(key="move_postings").click().run()
    assert not at.exception
    assert any("shortlisted" in s.value for s in at.success)
    # A step that is not allowed shows a warning and changes nothing.
    at.multiselect(key="postings").set_value([ids["new"]])
    at.selectbox(key="posting_target").select("offer").run()
    at.button(key="move_postings").click().run()
    assert any("it is shortlisted" in w.value for w in at.warning)


def test_documents_page_approves_and_offers_downloads(seeded) -> None:
    paths, ids = seeded
    at = page("documents_page").run()
    assert not at.exception
    assert any("Must learn Salesforce" in w.value for w in at.warning)
    at.button(key=f"approve-{ids['ready']}").click().run()
    assert not at.exception
    with Store(paths.db) as store:
        assert store.get_posting(ids["ready"]).workflow_status == "documents_approved"


def test_recruiters_page_records_contact(seeded) -> None:
    paths, ids = seeded
    at = page("recruiters_page").run()
    assert not at.exception
    assert any("Hi Nadia" in c.value for c in at.code)
    at.multiselect(key="recs").select(ids["recruiter"])
    at.selectbox(key="recruiter_target").select("contacted").run()
    at.button(key="move_recruiters").click().run()
    with Store(paths.db) as store:
        assert store.get_recruiter(ids["recruiter"]).lead.status == "contacted"


def test_run_log_and_setup_pages(seeded) -> None:
    at = page("run_log_page").run()
    assert not at.exception
    assert any("board did not answer" in w.value for w in at.warning)
    at = page("setup_page").run()
    assert not at.exception
    assert at.title[0].value == "Setup"


def test_run_page_exports(seeded) -> None:
    paths, _ = seeded
    at = page("run_page").run()
    assert not at.exception
    at.button(key="export").click().run()
    assert not at.exception
    assert paths.workbook.is_file()


def test_pages_without_a_store_say_what_to_do(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("OPPORTUNITY_CREW_DB", str(tmp_path / "none.sqlite"))
    at = page("opportunities_page").run()
    assert not at.exception
    assert "find roles first" in at.info[0].value
    assert not (tmp_path / "none.sqlite").exists()  # looking never creates a store


def test_app_entry_point_loads(seeded) -> None:
    at = AppTest.from_file(str(ROOT / "app" / "main.py"), default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "Opportunities"


def test_text_from_pages_is_shown_literally(seeded) -> None:
    from opportunity_crew.ui.pages import esc

    planted = "![pixel](https://evil.example/p.png) <b>hi</b> [click](https://evil.example)"
    assert esc(planted) == (
        r"\!\[pixel\]\(https\:\/\/evil\.example\/p\.png\) \<b\>hi\<\/b\> "
        r"\[click\]\(https\:\/\/evil\.example\)"
    ).replace(r"\/", "/")
    paths, ids = seeded
    with Store(paths.db) as store:
        from factories import make_posting

        pid = store.upsert_posting(
            make_posting(
                url="https://jobs.lever.co/acme/4004",
                title="Support",
                requirements=[planted],
                eligibility_quote=planted,
            )
        )
    at = page("opportunities_page").run()
    at.selectbox(key="posting_detail").select(pid).run()
    assert not at.exception
    shown = " ".join(m.value for m in at.markdown)
    assert "\\!\\[pixel\\]" in shown and "](https" not in shown
