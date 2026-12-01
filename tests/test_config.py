import os
import stat

import pytest

from mosaic import config


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    """A .env file of its own, and os.environ restored after the test."""
    monkeypatch.setattr(config, "_from_environment", set(os.environ) | {"MOSAIC_TEST_FROM_SHELL"})
    monkeypatch.setenv("MOSAIC_TEST_FROM_SHELL", "shell")
    for name in ("MOSAIC_TEST_A", "MOSAIC_TEST_B", "MOSAIC_TEST_C"):
        monkeypatch.delenv(name, raising=False)
    yield str(tmp_path / "mosaic" / "mosaic.env")
    for name in ("MOSAIC_TEST_A", "MOSAIC_TEST_B", "MOSAIC_TEST_C"):
        os.environ.pop(name, None)


def test_parse_env():
    text = """
# a comment
DEMO_URL=http://localhost:9999
export DEMO_API_KEY = abc.def-123
QUOTED="two words # not a comment \\"here\\""
SINGLE='kept \\n as written'
TRAILING=value # a comment
EMPTY=
"""
    assert config.parse_env(text) == {
        "DEMO_URL": "http://localhost:9999",
        "DEMO_API_KEY": "abc.def-123",
        "QUOTED": 'two words # not a comment "here"',
        "SINGLE": "kept \\n as written",
        "TRAILING": "value",
        "EMPTY": "",
    }


@pytest.mark.parametrize("text", ["NO_EQUALS", "1NAME=x", 'OPEN="unclosed', "OPEN='unclosed"])
def test_parse_env_refuses(text):
    with pytest.raises(ValueError):
        config.parse_env(text)


def test_format_env_reads_back():
    values = {"PLAIN": "http://host:9999/x", "SPACES": "a b", "QUOTES": 'say "hi" \\ there', "LINES": "1\n2", "EMPTY": ""}
    assert config.parse_env(config.format_env(values)) == values


def test_save_env_is_private_and_applies(env_file):
    config.save_env({"MOSAIC_TEST_A": "1", "MOSAIC_TEST_B": "two words"}, env_file)
    assert stat.S_IMODE(os.stat(env_file).st_mode) == 0o600
    assert config.read_env(env_file) == {"MOSAIC_TEST_A": "1", "MOSAIC_TEST_B": "two words"}
    assert os.environ["MOSAIC_TEST_B"] == "two words"
    config.save_env({"MOSAIC_TEST_A": "1"}, env_file)  # B removed from the file: from os.environ too
    assert "MOSAIC_TEST_B" not in os.environ


def test_the_shell_environment_wins_over_the_file(env_file):
    config.save_env({"MOSAIC_TEST_FROM_SHELL": "file", "MOSAIC_TEST_C": "file"}, env_file)
    config.load_env(env_file)
    assert os.environ["MOSAIC_TEST_FROM_SHELL"] == "shell"
    assert os.environ["MOSAIC_TEST_C"] == "file"
    assert config.overridden("MOSAIC_TEST_FROM_SHELL")


def test_a_broken_file_is_ignored(env_file):
    os.makedirs(os.path.dirname(env_file))
    with open(env_file, "w") as f:
        f.write("not a line\n")
    assert config.read_env(env_file) == {}


@pytest.mark.gui
def test_configuration_dialog(player, monkeypatch, tmp_path):
    from PySide6.QtCore import Qt

    monkeypatch.setattr(config, "env_path", lambda: str(tmp_path / "mosaic.env"))
    monkeypatch.setattr(config, "_from_environment", set(os.environ))
    from mosaic.plugins.loader import PluginInfo

    infos = [PluginInfo("demo", "mosaic-demo", "1.0", status="loaded")]
    dialog = config.ConfigDialog(player, infos, [], discover=lambda: [(None, infos[0])])
    plugins = dialog.plugin_list
    assert [plugins.topLevelItem(i).text(0) for i in range(plugins.topLevelItemCount())] == ["demo"]
    assert plugins.topLevelItem(0).text(1) == "mosaic-demo 1.0"
    assert plugins.topLevelItem(0).text(2) == "loaded"

    dialog.add_env_row("MOSAIC_TEST_A", "secret")
    assert dialog.value_delegate.displayText("secret", None) == "•" * 10  # hidden by default
    dialog.add_env_row("not valid", "x")
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted  # stays open
    assert "can't be a variable name" in dialog.env_error.text()
    assert not os.path.exists(tmp_path / "mosaic.env")

    dialog.env_table.removeRow(1)
    plugins.topLevelItem(0).setCheckState(0, Qt.Unchecked)
    dialog.accept()
    assert dialog.result() == dialog.DialogCode.Accepted
    try:
        assert config.read_env(str(tmp_path / "mosaic.env")) == {"MOSAIC_TEST_A": "secret"}
        assert os.environ["MOSAIC_TEST_A"] == "secret"
        assert config.disabled_plugins(player.settings) == ["demo"]
    finally:
        os.environ.pop("MOSAIC_TEST_A", None)
        player.settings.setValue("plugins/disabled", [])
