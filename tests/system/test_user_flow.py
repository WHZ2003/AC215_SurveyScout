"""System test: the whole stack, driven through a browser the way a user would.

Runs only when SYSTEM_TEST_URL names a running frontend. CI starts the stack with
docker compose, the offline model (no API keys) and the 40-paper snapshot in
tests/system/fixtures, which the collector reuses instead of calling arXiv. To run it locally:

    mkdir -p data/raw && cp -R tests/system/fixtures/raw/arxiv data/raw/arxiv
    LLM_PROVIDER=offline RELEVANCE_PROVIDER=offline COLLECT_MAX_RESULTS=40 \
        COLLECT_REFERENCES=false docker compose up --build --detach
    uv run --group system playwright install chromium
    SYSTEM_TEST_URL=http://localhost:3000 uv run --group system pytest tests/system

The offline model admits no papers (scope checks need a model), so these tests check that every
service is wired together and every page works, not the quality of a review.
"""

import json
import os
import re
import urllib.request

import pytest

APP = os.environ.get("SYSTEM_TEST_URL", "").rstrip("/")
API = os.environ.get("SYSTEM_TEST_API_URL", "http://localhost:9000").rstrip("/")
if not APP:
    pytest.skip("SYSTEM_TEST_URL is not set: no running stack to test", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright  # noqa: E402

REVIEW_TIMEOUT_MS = 180_000


def get_json(path):
    with urllib.request.urlopen(API + path, timeout=30) as response:  # noqa: S310 - http(s) from env
        return json.load(response)


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(30_000)
        yield page
        browser.close()


def test_api_is_healthy_and_the_library_is_indexed():
    assert get_json("/health")["status"] == "ok"
    library = get_json("/api/v1/status")["library"]
    assert library["papers"] > 0
    assert library["chunks"] > 0


def test_search_shows_papers(page):
    page.goto(APP)
    expect(page.get_by_text(re.compile(r"\d+ papers ·"))).to_be_visible()
    page.get_by_label("Search query").fill("language models")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page.locator(".result .title").first).to_be_visible()


def test_review_runs_to_a_report_and_its_project_knowledge_opens(page):
    page.goto(APP)
    page.get_by_label("Research question").fill(
        "How are large language models evaluated on long documents?"
    )
    page.locator("#rounds").select_option("1")
    page.get_by_role("button", name="Start review").click()
    page.wait_for_url(re.compile(r"/runs/[0-9a-f]+$"))
    expect(page.locator(".badge").first).to_have_text("done", timeout=REVIEW_TIMEOUT_MS)
    expect(page.get_by_role("heading", name=re.compile(r"^Report"))).to_be_visible()
    run_id = page.url.rsplit("/", 1)[1]

    page.get_by_role("link", name="Inspect and manage project knowledge").click()
    expect(page.get_by_role("heading", name=f"Project knowledge: run:{run_id}")).to_be_visible()
    # Not get_by_role("alert"): Next.js adds a route announcer with that role to every page.
    expect(page.locator(".error")).to_have_count(0)


def test_missing_review_shows_not_found(page):
    page.goto(f"{APP}/runs/doesnotexist")
    expect(page.get_by_role("heading", name="Review not found")).to_be_visible()
    expect(page.get_by_role("link", name="Back to the reviews")).to_be_visible()
