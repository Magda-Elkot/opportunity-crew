"""The walkthrough notebook runs top to bottom, so it cannot drift from the code."""

from __future__ import annotations

import json
from pathlib import Path

NOTEBOOK = Path(__file__).resolve().parents[2] / "notebooks" / "walkthrough.ipynb"


def test_walkthrough_runs_offline(capsys) -> None:
    cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    code = [c for c in cells if c["cell_type"] == "code"]
    assert code and all(not c["outputs"] for c in code), "commit the notebook without outputs"
    namespace: dict = {}
    for cell in code:
        exec(compile("".join(cell["source"]), str(NOTEBOOK), "exec"), namespace)  # noqa: S102
    out = capsys.readouterr().out
    assert "eligibility: eligible" in out
    assert "to_verify ['instructions_in_page']" in out
    assert "rejected: Support Agent" in out  # EGP is excluded
    assert "only a human can set" in out and "not changed: it is shortlisted" in out
    assert "tool -> Salesforce" in out
    assert "status: documents_ready" in out
    from opportunity_crew.tools.docx_builder import docx_text

    cv = docx_text(namespace["built"].package.cv_path)
    assert "Zendesk" in cv and "Salesforce" not in cv  # the ad's gap is never claimed
