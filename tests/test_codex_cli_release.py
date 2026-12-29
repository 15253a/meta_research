from __future__ import annotations

import stat
from pathlib import Path
import pytest

from meta_research.paths import DataRoot, DataRootError, prepare_data_root


def _fake_install(install_root: Path, version: str = "0.210.0") -> Path:
    executable = install_root / "node_modules/.bin/codex"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text(f"#!/bin/sh\necho 'codex-cli {version}'\n", encoding="utf-8")
    executable.chmod(0o755)
    return executable


def test_data_root_private_cli_accepts_any_upgraded_version_without_manifest_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared"
    monkeypatch.setenv("META_RESEARCH_PROVIDER_TOOLS", str(shared))
    data = prepare_data_root(tmp_path / "data")
    private_cli = _fake_install(data.codex_cli_install_root, "0.999.0")
    _fake_install(shared / "codex-cli/installs/0.159.0", "0.159.0")

    assert data.validated_codex_cli_executable() == private_cli.absolute()
    assert data.deployment_codex_cli_executable() == private_cli.absolute()


def test_shared_versioned_installs_select_newest_semver_automatically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared"
    monkeypatch.setenv("META_RESEARCH_PROVIDER_TOOLS", str(shared))
    data = prepare_data_root(tmp_path / "data")
    _fake_install(shared / "codex-cli/installs/0.159.0", "0.159.0")
    newest = _fake_install(shared / "codex-cli/installs/0.245.1", "0.245.1")

    assert data.validated_codex_cli_executable() == newest.absolute()


def test_explicit_env_override_and_symlink_escape_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = prepare_data_root(tmp_path / "data")
    outside = tmp_path / "outside-codex"
    outside.write_text("#!/bin/sh\necho 'codex-cli 0.300.0'\n", encoding="utf-8")
    outside.chmod(stat.S_IRWXU)

    # Managed symlink escaping install root is still rejected
    escaped_link = data.codex_cli_executable
    escaped_link.parent.mkdir(parents=True, exist_ok=True)
    escaped_link.symlink_to(outside)
    with pytest.raises(DataRootError, match="escapes its install root"):
        data.validated_codex_cli_executable()

    # Explicit operator env override works for host-upgraded executables
    monkeypatch.setenv("META_RESEARCH_CODEX_EXECUTABLE", str(outside))
    assert data.validated_codex_cli_executable() == outside.absolute()
