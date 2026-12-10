"""Streamlit entry point. Start it with `uv run opportunity-crew ui` (this computer only)."""

import streamlit as st

from opportunity_crew.ui import pages

st.set_page_config(page_title="Opportunity Crew", layout="wide")
pages.sidebar(pages.ui_paths())
st.navigation(
    [
        st.Page(pages.opportunities_page, title="Opportunities", default=True),
        st.Page(pages.recruiters_page, title="Recruiters", url_path="recruiters"),
        st.Page(pages.documents_page, title="Documents", url_path="documents"),
        st.Page(pages.run_page, title="Run", url_path="run"),
        st.Page(pages.run_log_page, title="Run log", url_path="run-log"),
        st.Page(pages.setup_page, title="Setup", url_path="setup"),
    ]
).run()
