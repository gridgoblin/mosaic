import os
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox

from mosaic import config
from mosaic.plugins import installer
from mosaic.plugins.loader import PluginInfo
from mosaic.testing import click, wait_until


@pytest.fixture
def plugin_folder(tmp_path):
    folder = tmp_path / "mosaic-demo"
    folder.mkdir()
    (folder / "pyproject.toml").write_text("[project]\nname = 'mosaic-demo'\n")
    return folder


def test_sources(plugin_folder, tmp_path):
    (tmp_path / "demo-1.0-py3-none-any.whl").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("")
    assert installer.source_kind(str(plugin_folder)) == "folder"
    assert installer.source_kind(str(tmp_path / "demo-1.0-py3-none-any.whl")) == "file"
    assert installer.source_kind("git+https://example.invalid/mosaic-demo.git") == "url"
    assert installer.source_kind("mosaic-demo") == "package"
    for bad in ("", str(tmp_path), str(tmp_path / "notes.txt"), "./missing", "two words"):
        with pytest.raises(ValueError):
            installer.source_kind(bad)


def test_commands_use_mosaics_own_python(plugin_folder):
    command = installer.install_command(f" {plugin_folder} ")
    assert command[:3] == [sys.executable, "-m", "pip"]
    assert command[-3:] == ["install", "-e", str(plugin_folder)]  # editable
    assert installer.install_command("mosaic-demo")[-2:] == ["install", "mosaic-demo"]
    assert installer.uninstall_command("mosaic-demo")[-3:] == ["uninstall", "-y", "mosaic-demo"]
    assert installer.restart_command(["/a.mkv"]) == [sys.executable, "-m", "mosaic", "/a.mkv"]


def test_mosaic_runs_from_a_virtualenv_it_can_install_into():
    assert installer.cannot_install() is None


def test_dependents(monkeypatch):
    class Dist:
        def __init__(self, name, requires):
            self.metadata, self.requires = {"Name": name}, requires

    found = [Dist("mosaic-demo", ["mosaic>=0.1,<1"]), Dist("mosaic-sync", ["mosaic_demo (>=0.1)", "httpx"]),
             Dist("mosaic-docs", ["mosaic-demo; extra == 'docs'"]), Dist("other", None)]  # fmt: skip
    monkeypatch.setattr(installer, "distributions", lambda: found)
    assert installer.dependents("mosaic-demo") == ["mosaic-sync"]  # not an optional extra
    assert installer.dependents("mosaic") == ["mosaic-demo"]


def test_a_restart_doesnt_take_the_env_file_values_as_the_shells(monkeypatch):
    monkeypatch.setenv("MOSAIC_TEST_SHELL", "shell")
    monkeypatch.setenv("MOSAIC_TEST_FILE", "file")
    monkeypatch.setattr(config, "_from_environment", set(os.environ) - {"MOSAIC_TEST_FILE"})
    environment = config.original_environment()
    assert environment["MOSAIC_TEST_SHELL"] == "shell" and "MOSAIC_TEST_FILE" not in environment


# In the window


def fake_pip(monkeypatch, code):
    """pip replaced by a Python one-liner: nothing is installed in the virtualenv."""
    monkeypatch.setattr(installer, "PIP", [sys.executable, "-c", code])


def run_modal(monkeypatch):
    """PipDialog.exec() that shows the dialog and returns once its command is done."""

    def exec_(dialog):
        dialog.show()
        wait_until(lambda: dialog.run is not None and not dialog.run.running(), 10, "pip didn't finish")
        dialog.close()

    monkeypatch.setattr(config.PipDialog, "exec", exec_)


@pytest.mark.gui
def test_pip_runs_in_the_background_and_reports(qapp):
    outputs, results = [], []
    run = installer.PipRun([sys.executable, "-c", "print('hello')"])
    run.output.connect(outputs.append)
    run.finished.connect(results.append)
    run.start()
    wait_until(lambda: results, 10, "no end")
    assert results == [True] and "hello" in "".join(outputs)
    failing = installer.PipRun([sys.executable, "-c", "raise SystemExit(1)"])
    failing.finished.connect(results.append)
    failing.start()
    wait_until(lambda: len(results) == 2, 10, "no end")
    assert results[1] is False


@pytest.mark.gui
def test_the_install_dialog_shows_the_command_then_runs_it(qapp, monkeypatch, plugin_folder):
    fake_pip(monkeypatch, "import sys; print('pip', *sys.argv[1:])")
    dialog = config.PipDialog(None, "Install a plugin")
    dialog.show()
    try:
        assert not dialog.install_button.isEnabled()
        dialog.source.setText("./nowhere")
        assert "doesn't exist" in dialog.command_label.text() and not dialog.install_button.isEnabled()
        dialog.source.setText(str(plugin_folder))
        assert f"install -e {plugin_folder}" in dialog.command_label.text()
        click(dialog.install_button)
        wait_until(lambda: dialog.succeeded, 10, "not installed")
        assert f"pip install -e {plugin_folder}" in dialog.output.toPlainText()
        assert dialog.result_label.text() == "Done."
        assert dialog.buttons.button(QDialogButtonBox.Close).isEnabled()
    finally:
        dialog.close()


@pytest.mark.gui
def test_installing_and_uninstalling_from_the_plugins_tab(player, monkeypatch, plugin_folder):
    fake_pip(monkeypatch, "pass")
    run_modal(monkeypatch)
    running = PluginInfo("other", "mosaic-other", "0.1.0", status="loaded")
    demo = PluginInfo("demo", "mosaic-demo", "1.0")
    installed = [running]
    restarts = []
    dialog = config.ConfigDialog(
        player, [running], [], restart=lambda: restarts.append(1), discover=lambda: [(None, i) for i in installed]
    )
    rows = dialog.plugin_list
    assert not dialog.restart_bar.isVisibleTo(dialog)

    def install(exec_dialog):  # what "pip install" changes: the plugin is now found
        exec_dialog.source.setText(str(plugin_folder))
        exec_dialog.install()
        installed.append(demo)
        wait_until(lambda: not exec_dialog.run.running(), 10, "pip didn't finish")

    monkeypatch.setattr(config.PipDialog, "exec", install)
    told = []
    monkeypatch.setattr(config.QMessageBox, "information", lambda *a: told.append(a[2]))
    dialog.install_plugin()
    assert told == ["Installed: demo."]
    assert [(rows.topLevelItem(i).text(0), rows.topLevelItem(i).text(2)) for i in range(2)] == [
        ("demo", config.INSTALLED),
        ("other", "loaded"),
    ]
    assert dialog.restart_bar.isVisibleTo(dialog)

    run_modal(monkeypatch)
    monkeypatch.setattr(config.QMessageBox, "question", lambda *a: QMessageBox.Yes)
    rows.setCurrentItem(rows.topLevelItem(1))
    assert dialog.uninstall_button.isEnabled()
    installed.remove(running)
    dialog.uninstall_plugin()
    other_row = rows.topLevelItem(1)
    assert other_row.text(2) == config.UNINSTALLED
    assert not other_row.flags() & Qt.ItemIsUserCheckable

    click(dialog.restart_button)
    wait_until(lambda: restarts, 2, "no restart")
    assert dialog.result() == dialog.DialogCode.Accepted


@pytest.mark.gui
def test_unchecking_a_plugin_offers_a_restart(player):
    info = PluginInfo("demo", "mosaic-demo", "1.0", status="loaded")
    dialog = config.ConfigDialog(player, [info], [], discover=lambda: [(None, info)])
    assert not dialog.restart_bar.isVisibleTo(dialog)
    dialog.plugin_list.topLevelItem(0).setCheckState(0, Qt.Unchecked)
    assert dialog.restart_bar.isVisibleTo(dialog)
    assert not dialog.restart_button.isVisibleTo(dialog)  # no restart given: only the note
    dialog.reject()


@pytest.mark.gui
def test_restarting_keeps_the_playlist(player, monkeypatch):
    monkeypatch.setattr(player, "close", lambda: None)  # the window stays for the other tests
    try:
        player.restart()
        assert player.restart_command == installer.restart_command([player.playlist.item(0).data(Qt.UserRole)])
    finally:
        player.restart_command = None
