import subprocess
from datetime import date

import pytest
from typer.testing import CliRunner

import liber.cli
from liber.cli import app
from liber.config import resolve_vault
from liber.errors import LiberError, VaultExistsError
from liber.scaffold import init_vault
from liber.vaultconfig import load_vault_config


def git(vault, *args):
    return subprocess.run(["git", *args], cwd=vault, capture_output=True, text=True, check=True).stdout


def test_layout(vault):
    for rel in [
        "AGENTS.md", "CLAUDE.md", "README.md", "inbox.md", "open-questions.md", "liber.toml", ".gitignore",
        "core/identity.md", "core/personality.md", "core/values.md", "core/preferences.md",
        "career/timeline.md", "career/skills.md", "goals/current.md", "health/overview.md", "finance/overview.md", "log/2026.md",
        "_templates/person.md", "_templates/journal.md", "inbox/.gitkeep", "people/.gitkeep", "interests/.gitkeep",
        "career/projects/.gitkeep", "sources/notes/.gitkeep", "sources/documents/.gitkeep",
        "sources/interviews/.gitkeep",
    ]:
        assert (vault / rel).exists(), rel
    assert not list(vault.rglob("dot-*"))
    assert not list(vault.rglob("YEAR*"))


def test_rendering(vault):
    assert "updated: 2026-09-30" in (vault / "core/identity.md").read_text()
    assert "# 2026" in (vault / "log/2026.md").read_text()
    person = (vault / "_templates/person.md").read_text()
    assert "{{date}}" in person and "{{title}}" in person
    assert "{{date:dddd, MMMM D, YYYY}}" in (vault / "_templates/journal.md").read_text()
    assert "{{today}}" not in (vault / "AGENTS.md").read_text()


def test_skills_are_symlinked(vault, fake_skills):
    for name in ("ingest", "review"):
        link = vault / ".claude" / "skills" / name
        assert link.is_symlink()
        assert link.resolve() == (fake_skills / name).resolve()


def test_git_initialized_and_clean(vault):
    assert "initialize vault" in git(vault, "log", "--oneline")
    assert git(vault, "status", "--porcelain") == ""


def test_config_loads(vault):
    cfg = load_vault_config(vault)
    assert cfg.folders["career/projects"] == "project"
    assert cfg.type_for("people") == "person"
    assert cfg.type_for("health") == "health"
    assert cfg.type_for("finance") == "finance"


def test_refuses_non_empty_target(tmp_path, fake_skills):
    target = tmp_path / "v"
    target.mkdir()
    (target / "keep.txt").write_text("mine")
    with pytest.raises(VaultExistsError):
        init_vault(target, fake_skills)
    assert [p.name for p in target.iterdir()] == ["keep.txt"]


def test_accepts_existing_empty_dir(tmp_path, fake_skills):
    target = tmp_path / "v"
    target.mkdir()
    init_vault(target, fake_skills, today=date(2026, 1, 1))
    assert (target / "log/2026.md").exists()


def test_missing_skill_is_an_error(tmp_path):
    with pytest.raises(LiberError, match="ingest"):
        init_vault(tmp_path / "v", tmp_path / "no-skills")


def test_cli_init_writes_config(tmp_path, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    target = tmp_path / "myvault"
    result = CliRunner().invoke(app, ["init", str(target)])
    assert result.exit_code == 0, result.output
    assert resolve_vault().resolve() == target.resolve()
    assert "/ingest" in result.output


def test_cli_init_refuses_non_empty(tmp_path, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    (tmp_path / "x.txt").write_text("x")
    result = CliRunner().invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 1
    assert "error:" in result.output


def test_init_creates_empty_ledger(vault):
    ledger = vault / "ledger.jsonl"
    assert ledger.is_file()
    assert ledger.read_text(encoding="utf-8") == ""


def _link(vault, name):
    return vault / ".claude" / "skills" / name


def test_link_skills_is_a_noop_when_current(vault, fake_skills):
    from liber.scaffold import link_skills

    assert link_skills(vault, fake_skills) == []


def test_link_skills_repairs_broken_and_stale_links(vault, fake_skills, tmp_path):
    from liber.scaffold import link_skills

    _link(vault, "ingest").unlink()
    _link(vault, "ingest").symlink_to(tmp_path / "gone" / "ingest", target_is_directory=True)
    _link(vault, "review").unlink()
    assert link_skills(vault, fake_skills) == ["ingest", "review"]
    for name in ("ingest", "review"):
        assert _link(vault, name).resolve() == (fake_skills / name).resolve()


def test_link_skills_follows_a_moved_repo(vault, fake_skills, tmp_path):
    from liber.scaffold import link_skills

    moved = tmp_path / "moved-skills"
    fake_skills.rename(moved)
    assert not (_link(vault, "ingest") / "SKILL.md").exists()
    assert link_skills(vault, moved) == ["ingest", "review"]
    assert (_link(vault, "ingest") / "SKILL.md").is_file()


def test_link_skills_never_replaces_a_real_directory(vault, fake_skills):
    from liber.scaffold import link_skills

    _link(vault, "review").unlink()
    _link(vault, "review").mkdir()
    (_link(vault, "review") / "SKILL.md").write_text("my own", encoding="utf-8")
    with pytest.raises(LiberError, match="review"):
        link_skills(vault, fake_skills)
    assert (_link(vault, "review") / "SKILL.md").read_text() == "my own"


def test_any_command_relinks_skills(configured_vault, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    _link(configured_vault, "ingest").unlink()
    result = CliRunner().invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert _link(configured_vault, "ingest").resolve() == (fake_skills / "ingest").resolve()
    assert "relinked" in result.output


def test_relinking_failure_does_not_break_commands(configured_vault, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    _link(configured_vault, "review").unlink()
    _link(configured_vault, "review").mkdir()
    result = CliRunner().invoke(app, ["status"])
    assert result.exit_code == 0, result.output


def test_commands_work_without_a_vault(tmp_path, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    result = CliRunner().invoke(app, ["init", str(tmp_path / "fresh")])
    assert result.exit_code == 0, result.output


def test_cli_link_skills(configured_vault, fake_skills, monkeypatch):
    monkeypatch.setattr(liber.cli, "default_skills_dir", lambda: fake_skills)
    _link(configured_vault, "review").unlink()
    _link(configured_vault, "review").mkdir()
    result = CliRunner().invoke(app, ["link-skills"])
    assert result.exit_code == 1
    assert "review" in result.output
    _link(configured_vault, "review").rmdir()
    result = CliRunner().invoke(app, ["link-skills"])
    assert result.exit_code == 0, result.output
    assert _link(configured_vault, "review").is_symlink()
