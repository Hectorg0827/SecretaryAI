"""The QuickBooks Desktop helper is packaged into the Windows installer.

Offline consistency checks between the four places that must agree:
the PyInstaller spec (executable name), the staging script, the Windows-only
Tauri config (bundled resource) and connector.rs (the path it launches).
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAURI = ROOT / "desktop" / "src-tauri"


def _load_build_script():
    spec = importlib.util.spec_from_file_location("build_qb_connector", ROOT / "scripts" / "build_qb_connector.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_windows_installer_bundles_the_helper():
    conf = json.loads((TAURI / "tauri.windows.conf.json").read_text())
    assert conf["bundle"]["resources"] == ["resources/SecretaryAIConnector.exe"]


def test_base_config_does_not_bundle_it_on_macos_or_linux():
    conf = json.loads((TAURI / "tauri.conf.json").read_text())
    assert "SecretaryAIConnector" not in json.dumps(conf.get("bundle", {}))


def test_launcher_path_matches_bundled_resource():
    rust = (TAURI / "src" / "connector.rs").read_text()
    windows_path = re.search(
        r'#\[cfg\(target_os = "windows"\)\]\s*const CONNECTOR_RESOURCE: &str = "([^"]+)"', rust)
    assert windows_path and windows_path.group(1) == "resources/SecretaryAIConnector.exe"


def test_spec_and_staging_script_agree_on_the_name():
    spec = (ROOT / "connector" / "connector.spec").read_text()
    assert 'name="SecretaryAIConnector"' in spec
    build = _load_build_script()
    assert build.exe_filename("win32") == "SecretaryAIConnector.exe"
    assert build.exe_filename("linux") == "SecretaryAIConnector"
    assert build.STAGE_DIR == TAURI / "resources"


def test_staged_binary_is_never_committed():
    assert "desktop/src-tauri/resources/SecretaryAIConnector*" in (ROOT / ".gitignore").read_text()


def test_release_builds_the_helper_before_the_windows_installer():
    wf = (ROOT / ".github" / "workflows" / "release-desktop.yml").read_text()
    stage = wf.index("python scripts/build_qb_connector.py")
    tauri = wf.index("uses: tauri-apps/tauri-action")
    assert stage < tauri
    assert "matrix.platform == 'windows-latest'" in wf[wf.rindex("- name:", 0, stage):stage]
    assert "NOT included in this installer" not in wf


def test_install_doc_exists_with_numbered_steps():
    doc = (ROOT / "docs" / "QB_DESKTOP_CONNECTOR.md").read_text()
    assert re.search(r"^1\. ", doc, re.M) and "--selfcheck" in doc
