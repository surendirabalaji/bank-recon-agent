"""Guided demo home page (app/demo): steps render, replay works without a key, live needs one."""

import re
import time
from pathlib import Path

import pytest

import app.demo as demo
from app.demo import jobs
from app.review import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "OUT", tmp_path / "output")
    monkeypatch.setattr(demo, "BANK_URL", "http://127.0.0.1:9")  # nothing listens here
    jobs.JOBS.clear()
    app = create_app({"TESTING": True, "REVIEW_DB": str(tmp_path / "output" / "audit.db"),
                      "DEMO_REPLAY_SPEED": 0})
    return app.test_client()


def post(c, url):
    html = c.get("/?step=bot").get_data(as_text=True)  # also sets the session's CSRF token
    token = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    return c.post(url, data={"csrf": token})


def wait(step):
    for _ in range(250):
        if not jobs.JOBS[step].running:
            return jobs.JOBS[step]
        time.sleep(0.02)
    raise AssertionError(f"{step} job did not finish")


def test_every_step_renders_with_its_sentence(client):
    for step, title, sentence in demo.STEPS:
        html = client.get(f"/?step={step}").get_data(as_text=True)
        assert title in html and sentence[:40] in html
    assert "Company ledger (13 rows)" in client.get("/").get_data(as_text=True)


def test_replay_runs_the_whole_flow_without_a_key(client, monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert post(client, "/demo/run/bot/replay").get_json() == {"started": True}
    assert wait("bot").ok
    html = client.get("/?step=bot").get_data(as_text=True)
    assert "Verified but actually wrong" in html and "Bot is wrong" in html and "<b>111</b>" in html

    assert post(client, "/demo/run/agent/replay").status_code == 200
    assert wait("agent").ok
    assert (tmp_path / "output" / "snapshots" / "L-004.sqlite").exists()
    html = client.get("/?step=agent").get_data(as_text=True)
    assert "13/13" in html and 'href="/item/L-004#scratchpad"' in html
    assert "13 of 13 pending" in client.get("/review").get_data(as_text=True)
    learning = client.get("/?step=learning").get_data(as_text=True)
    assert "DUPLICATE" in learning
    # The saved run is the v3 recording (D31), re-routed with the D34 score at the 90% cut-off: the right
    # L-004 / L-008 short checks agree with the fields and are now handled automatically.
    assert "After (reference-convention v3)" in learning
    assert "Not escalated: suggested auto-adjust, waiting for a person's approval" in learning
    agent = client.get("/?step=agent").get_data(as_text=True)
    assert 'id="walk-L-006"' in agent and 'id="walk-L-010"' in agent
    assert 'href="/item/L-010"' in agent  # the walkthrough links to the review screen once replayed
    assert "recorded with v2" not in learning


def test_agent_needs_the_bot_first_and_live_needs_a_key(client, monkeypatch):
    assert post(client, "/demo/run/agent/replay").status_code == 409
    post(client, "/demo/run/bot/replay")
    wait("bot")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = post(client, "/demo/run/agent/live")
    assert r.status_code == 409 and "OPENAI_API_KEY" in r.get_json()["error"]
    assert "Missing API key: OPENAI_API_KEY" in client.get("/?step=agent").get_data(as_text=True)


def test_live_bot_needs_the_bank_site(client):
    r = post(client, "/demo/run/bot/live")
    assert r.status_code == 409 and "not running" in r.get_json()["error"]


def test_start_over_clears_results(client, tmp_path):
    post(client, "/demo/run/bot/replay")
    wait("bot")
    assert (tmp_path / "output" / "bot_results.json").exists()
    post(client, "/demo/reset")
    assert not (tmp_path / "output" / "bot_results.json").exists()


def test_review_queue_still_never_reads_the_answer_key():
    assert all("answer_key" not in p.read_text() for p in Path("app/review").glob("*.py"))


def test_learning_step_shows_the_stage_d_table(client):
    html = client.get("/?step=learning").get_data(as_text=True)
    assert "Rules-only bot" in html and "Severity-weighted recall R_w" in html and "0.667" in html


def test_follow_up_numbers_are_labelled_apart_from_the_official_results(client):
    html = client.get("/?step=learning").get_data(as_text=True)
    assert "Official results" in html and "b18c2b1" in html
    assert "Follow-up check after seeing EVAL" in html and "not official results" in html
    assert html.index("Official results") < html.index("Follow-up check after seeing EVAL")


def test_each_step_says_what_you_will_see_and_the_demo_is_called_hand_picked(client):
    expected = {"problem": "13</b> ledger items", "bot": "2</b> Verified but actually an exception",
                "agent": "13/13</b> classified right", "review": "13</b> suggestions waiting",
                "learning": "1</b> rejected by a person"}
    for step, text in expected.items():
        html = client.get(f"/?step={step}").get_data(as_text=True)
        assert 'id="what-you-will-see"' in html and text in html, step
    agent = client.get("/?step=agent").get_data(as_text=True)
    assert "These 13 items are hand-picked" in agent and "85% verdict accuracy" in agent
    # the walkthroughs read the saved run before anything is replayed, and say how to open the item
    assert "Walkthrough: L-006" in agent and "Walkthrough: L-010" in agent
    assert "Replay the run above to open it on the review screen" in agent
    assert "B-189: retrieved by agent" in agent and "B-195: retrieved by agent" in agent  # D35 provenance
