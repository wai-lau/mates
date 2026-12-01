"""Requests a hand-launched Qwen leaves for the repo's Claude lead (bin/qwen-mask.sh writes them)."""
import subprocess

import cli
import leadrequests


def _setup(tmp_path, monkeypatch, text=None):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "src" / "my.repo"
    monkeypatch.setattr(cli, "_lead_root", lambda: root)
    p = leadrequests.path(root)
    if text is not None:
        p.parent.mkdir(parents=True)
        p.write_text(text)
    return root, p


def test_the_file_name_matches_the_sandbox_side(tmp_path, monkeypatch):
    root, p = _setup(tmp_path, monkeypatch)
    key = subprocess.run(["bash", "-c", "printf %s \"$1\" | tr -c 'A-Za-z0-9' '-'", "_", str(root)],
                         capture_output=True, text=True).stdout
    assert p.name == key + ".md" and p.parent == tmp_path / "state" / "qwen" / "requests"


def test_requests_show_capped_and_safe_then_clear(tmp_path, monkeypatch, capsys):
    _, p = _setup(tmp_path, monkeypatch, "x" * 9000 + "\nneed data/ for output\x1b[2J\n")
    assert leadrequests.requests_cmd(["--clear"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Qwen's text, possibly written by a web page")
    assert "need data/ for output?[2J" in out and len(out.split("---\n", 1)[1]) <= leadrequests.SHOW_MAX + 2
    assert p.read_text() == ""
    assert leadrequests.requests_cmd([]) == 0 and capsys.readouterr().out == "no requests\n"


def test_lead_commands_remind_while_requests_wait(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, "data/: write the export there\n")
    leadrequests.remind(True)
    assert "1 request line(s)" in capsys.readouterr().err
    leadrequests.remind(False)
    assert capsys.readouterr().err == ""


def test_a_linked_request_file_is_not_followed(tmp_path, monkeypatch):
    _, p = _setup(tmp_path, monkeypatch)
    p.parent.mkdir(parents=True)
    secret = tmp_path / "secret"
    secret.write_text("token")
    p.symlink_to(secret)
    assert leadrequests.pending(tmp_path / "src" / "my.repo") == ""
