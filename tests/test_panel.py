"""Qwen's side panel: "$X saved" at the lead's price in place of OpenCode's "$0.00 spent", and no
LSP section (mates turns language servers off, so it only ever said they were disabled)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)

@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


TUI = Path(__file__).resolve().parent.parent / "bin" / "qwen-tui"


def saved_mjs(tmp_path):
    """saved.js as an .mjs copy: node 18 (Qwen's sandbox has it) reads a .js file as CommonJS."""
    dest = tmp_path / "saved.mjs"
    shutil.copy(TUI / "saved.js", dest)
    return dest


def test_tui_config_swaps_opencode_s_context_and_lsp_sections_for_mates_context():
    tui = json.loads((TUI / "tui.json").read_text())
    assert "file:///opt/qwen-tui/context.js" in tui["plugin"]
    assert tui["plugin_enabled"] == {"internal:sidebar-todo": False, "internal:sidebar-context": False,
                                     "internal:sidebar-lsp": False}
    js = (TUI / "context.js").read_text()
    assert "saved" in js and "spent" not in js.split("*/")[-1].split("//")[0]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_saved_prices_tokens_at_the_lead_s_rates_with_the_previous_context_as_cache(tmp_path):
    msgs = [{"role": "user"},
            {"role": "assistant", "tokens": {"input": 10000, "output": 1000, "reasoning": 0, "cache": {"read": 0, "write": 0}}},
            {"role": "assistant", "tokens": {"input": 12000, "output": 500, "reasoning": 500, "cache": {"read": 0, "write": 0}}}]
    code = (f"import {{ saved, FALLBACK }} from '{saved_mjs(tmp_path)}'; "
            f"console.log(saved({json.dumps(msgs)}, FALLBACK).toFixed(6))")
    out = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True).stdout
    # 10K in at $4/M + 1K out at $20/M; then 11K held at $0.20/M + 1K new in + 1K out (incl. reasoning)
    assert out.strip() == f"{0.04 + 0.02 + 0.0022 + 0.004 + 0.02:.6f}"


def test_remove_clears_the_pane_s_brief(m):
    import cli
    cli._write_brief(str(m.root), 1, "an old task")
    assert (cli.brief_dir(str(m.root), 1) / "brief.md").exists()
    assert m.run("remove", 1, "--force")[0] == 0
    assert not (cli.brief_dir(str(m.root), 1) / "brief.md").exists()



@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_panel_prices_at_the_lead_s_model_from_price_json(tmp_path):
    f = tmp_path / "price.json"
    f.write_text(json.dumps({"model": "claude-sonnet-5-5", "input": 2, "output": 10, "cache_read": 0.1}))
    msgs = [{"role": "assistant", "tokens": {"input": 1000000, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}}]
    code = (f"import {{ saved, leadPrice }} from '{saved_mjs(tmp_path)}'; "
            f"console.log(saved({json.dumps(msgs)}, leadPrice('{f}')), saved({json.dumps(msgs)}, leadPrice('{tmp_path / 'none'}')))")
    out = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True).stdout
    assert out.split() == ["2", "4"]  # $2/M at Sonnet 5.5; Opus 5.5's $4/M when no price file is there


def test_lead_price_follows_the_lead_s_newest_model(tmp_path):
    import leadprice
    t = tmp_path / "lead.jsonl"
    t.write_text("".join(json.dumps({"type": "assistant", "message": {"model": m}}) + "\n"
                         for m in ("claude-opus-5-5", "claude-sonnet-5-5")))
    assert leadprice.lead_model(t) == "claude-sonnet-5-5"
    assert leadprice.price_for("claude-sonnet-5-5")["input"] == 2.0
    assert leadprice.price_for("claude-opus-5-5[1m]")["model"] == "claude-opus-5-5"
    assert leadprice.price_for("claude-opus-5")["input"] == 5.0  # not matched as opus-5-5
    assert leadprice.price_for("gpt-9") is None


def test_a_send_writes_the_lead_s_price_beside_the_brief(m, monkeypatch):
    import cli
    import leadprice
    monkeypatch.setattr(leadprice, "lead_model", lambda transcript: "claude-sonnet-5-5")
    m.send()
    p = json.loads((cli.brief_dir(str(m.root), 1) / "price.json").read_text())
    assert (p["model"], p["input"], p["output"], p["cache_read"]) == ("claude-sonnet-5-5", 2.0, 10.0, 0.1)
