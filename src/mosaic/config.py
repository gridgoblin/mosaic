"""The configuration: which plugins start, and environment values (such as a server's
address or an API key, for plugins) kept in a .env file that mosaic loads when it starts.

The file is ~/.config/mosaic/mosaic.env, readable only by its owner. A variable
already set in the environment mosaic is started from wins over the file, so a value
can be overridden for one run: NAME=value mosaic video.mkv
"""

import html
import os
import re
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .plugins import installer

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
PLAIN_VALUE = re.compile(r"[A-Za-z0-9_./:@%+,=~-]*$")  # written without quotes

_from_environment = None  # the names set before the file was loaded: they win over it


def config_dir():
    """mosaic's settings folder: mosaic.conf (QSettings "mosaic", "mosaic") and mosaic.env."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "mosaic")


def env_path():
    return os.path.join(config_dir(), "mosaic.env")


def parse_env(text):
    """{name: value} from .env text: NAME=value lines, "export " allowed, # comments,
    values in double quotes (with \\" \\\\ \\n escapes) or single quotes (as written)."""
    values = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        name, equals, value = line.partition("=")
        name = name.strip()
        if not equals or not NAME.match(name):
            raise ValueError(f"line {number}: expected NAME=value")
        value = value.strip()
        if value[:1] == '"':
            end = re.match(r'"((?:[^"\\]|\\.)*)"', value)
            if not end:
                raise ValueError(f"line {number}: unclosed double quote")
            value = re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], end[1])
        elif value[:1] == "'":
            end = value.find("'", 1)
            if end < 0:
                raise ValueError(f"line {number}: unclosed single quote")
            value = value[1:end]
        else:
            value = value.split(" #", 1)[0].strip()  # an unquoted value can end with a comment
        values[name] = value
    return values


def format_env(values):
    lines = ["# mosaic's environment values, loaded when it starts (File > Configuration)."]
    for name, value in values.items():
        if not PLAIN_VALUE.match(value):
            escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            value = f'"{escaped}"'
        lines.append(f"{name}={value}")
    return "\n".join(lines) + "\n"


def read_env(path=None):
    """The file's values; {} without a file, or with one that can't be read."""
    path = path or env_path()
    try:
        with open(path, encoding="utf-8") as f:
            return parse_env(f.read())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print(f"mosaic: {path}: {error}; its values are ignored", file=sys.stderr)
        return {}


def load_env(path=None):
    """Puts the file's values in os.environ, except those the environment already has."""
    global _from_environment
    if _from_environment is None:
        _from_environment = set(os.environ)
    values = read_env(path)
    for name, value in values.items():
        if name not in _from_environment:
            os.environ[name] = value
    return values


def save_env(values, path=None):
    """Writes the file (readable only by its owner), and applies it to os.environ."""
    global _from_environment
    if _from_environment is None:
        _from_environment = set(os.environ)
    path = path or env_path()
    old = read_env(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as f:
        f.write(format_env(values))
    os.chmod(temporary, 0o600)  # also when the file existed with wider rights
    os.replace(temporary, path)
    for name in set(old) - set(values) - _from_environment:
        os.environ.pop(name, None)
    for name, value in values.items():
        if name not in _from_environment:
            os.environ[name] = value


def overridden(name):
    """Whether the environment mosaic was started from sets this name: it wins."""
    return _from_environment is not None and name in _from_environment


def original_environment():
    """os.environ without the values the .env file added: what a restarted mosaic gets,
    so that it loads the file again (and the shell's values still win)."""
    if _from_environment is None:
        return dict(os.environ)
    return {name: value for name, value in os.environ.items() if name in _from_environment}


def disabled_plugins(settings):
    value = settings.value("plugins/disabled", [])
    if isinstance(value, str):  # QSettings gives a one-item list back as a string
        value = [value] if value else []
    return list(value or [])


class MaskedDelegate(QStyledItemDelegate):
    """Shows values as dots, and edits them hidden, unless shown."""

    def __init__(self, parent):
        super().__init__(parent)
        self.masked = True

    def displayText(self, value, locale):
        if self.masked and value:
            return "•" * 10
        return super().displayText(value, locale)

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        if self.masked:
            editor.setEchoMode(QLineEdit.Password)
        return editor


INSTALLED = "installed: starts at the next start"
UNINSTALLED = "uninstalled: gone at the next start"
PACKAGE = Qt.UserRole  # a plugin row's package name


class ConfigDialog(QDialog):
    """restart: called after OK to start mosaic again (the Restart now button), or None.
    discover: the plugins installed now (replaced in tests)."""

    def __init__(self, window, plugin_infos, pages, restart=None, discover=installer.discover):
        super().__init__(window)
        self.setWindowTitle("Configuration")
        self.resize(720, 480)
        self.settings = window.settings
        self.plugin_infos = plugin_infos
        self.restart = restart
        self.discover = discover
        self.restart_wanted = False
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_plugins(plugin_infos), "Plugins")
        self.tabs.addTab(self.build_environment(), "Environment")
        self.pages = []
        for title, factory in pages:
            page = factory(self)
            self.pages.append(page)
            self.tabs.addTab(page, title)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addWidget(self.tabs)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def build_plugins(self, infos):
        self.plugin_list = QTreeWidget()
        self.plugin_list.setHeaderLabels(["Plugin", "Package", "Status"])
        self.plugin_list.setRootIsDecorated(False)
        self.plugin_list.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.plugin_list.itemChanged.connect(lambda *_: self.show_restart_bar())
        self.plugin_list.currentItemChanged.connect(lambda *_: self.update_plugin_buttons())
        self.initially_disabled = set(disabled_plugins(self.settings))
        self.install_button = QPushButton("Install…")
        self.install_button.clicked.connect(self.install_plugin)
        self.uninstall_button = QPushButton("Uninstall")
        self.uninstall_button.clicked.connect(self.uninstall_plugin)
        why_not = installer.cannot_install()
        if why_not:
            self.install_button.setEnabled(False)
            self.install_button.setToolTip(why_not)
        buttons = QHBoxLayout()
        buttons.addWidget(self.install_button)
        buttons.addWidget(self.uninstall_button)
        buttons.addStretch(1)
        self.restart_bar = QWidget()
        self.restart_bar.setStyleSheet("background: #2a5d9f; color: white; border-radius: 3px;")
        bar = QHBoxLayout(self.restart_bar)
        bar.setContentsMargins(8, 4, 4, 4)
        bar.addWidget(QLabel("Plugins start or stop when mosaic starts again."), 1)
        self.restart_button = QPushButton("Restart now")
        self.restart_button.setStyleSheet("background: palette(button); color: palette(button-text);")
        self.restart_button.clicked.connect(self.restart_now)
        bar.addWidget(self.restart_button)
        self.restart_button.setVisible(self.restart is not None)
        note = QLabel(
            "Plugins are Python packages installed in mosaic's virtualenv. Unchecking one "
            "turns it off and keeps it installed. A plugin runs with your permissions: "
            "install only plugins you trust."
            + (f"\n{why_not}" if why_not else "")
        )
        note.setWordWrap(True)
        layout = QVBoxLayout()
        layout.addWidget(self.plugin_list)
        layout.addLayout(buttons)
        layout.addWidget(self.restart_bar)
        layout.addWidget(note)
        page = QWidget()
        page.setLayout(layout)
        self.refresh_plugins()
        return page

    def refresh_plugins(self):
        """The plugins running or not, and those installed or uninstalled since mosaic
        started (they change at the next start)."""
        checked = {}
        for i in range(self.plugin_list.topLevelItemCount()):  # keep what was (un)checked
            item = self.plugin_list.topLevelItem(i)
            checked[item.text(0)] = item.checkState(0)
        self.plugin_list.blockSignals(True)
        self.plugin_list.clear()
        installed = {info.name: info for _, info in self.discover()}
        rows = []
        for info in self.plugin_infos:
            status = info.status
            if info.package and info.name not in installed:
                status = UNINSTALLED
            rows.append((info, status))
        known = {info.name for info in self.plugin_infos}
        rows += [(info, INSTALLED) for name, info in installed.items() if name not in known]
        for info, status in sorted(rows, key=lambda row: row[0].name):
            package = f"{info.package} {info.version}".strip()
            item = QTreeWidgetItem([info.name, package, status])
            item.setData(0, PACKAGE, info.package)
            off = Qt.Unchecked if info.name in self.initially_disabled else Qt.Checked
            item.setCheckState(0, checked.get(info.name, off))
            item.setToolTip(2, status)
            if status == UNINSTALLED:
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
                for column in range(3):
                    item.setForeground(column, self.palette().placeholderText())
            self.plugin_list.addTopLevelItem(item)
        self.plugin_list.blockSignals(False)
        self.update_plugin_buttons()
        self.show_restart_bar()

    def update_plugin_buttons(self):
        item = self.plugin_list.currentItem()
        package = item.data(0, PACKAGE) if item else ""
        can = bool(package) and package != "mosaic" and item.text(2) != UNINSTALLED
        self.uninstall_button.setEnabled(can and installer.cannot_install() is None)

    def changed_plugins(self):
        """Whether anything on the Plugins tab waits for the next start."""
        for i in range(self.plugin_list.topLevelItemCount()):
            item = self.plugin_list.topLevelItem(i)
            if item.text(2) in (INSTALLED, UNINSTALLED):
                return True
            was_on = item.text(0) not in self.initially_disabled
            if was_on != (item.checkState(0) == Qt.Checked):
                return True
        return False

    def show_restart_bar(self):
        self.restart_bar.setVisible(self.changed_plugins())

    def install_plugin(self):
        before = {name for name, _ in self.plugin_names()}
        dialog = PipDialog(self, "Install a plugin")
        dialog.exec()
        if dialog.succeeded:
            self.refresh_plugins()
            new = sorted({name for name, _ in self.plugin_names()} - before)
            dialog_result = (
                f"Installed: {', '.join(new)}." if new
                else "Installed, but it has no mosaic plugin (nothing registered under "
                "the mosaic.plugins entry point group), or the plugin was already there."
            )
            QMessageBox.information(self, "Install a plugin", dialog_result)

    def plugin_names(self):
        for i in range(self.plugin_list.topLevelItemCount()):
            item = self.plugin_list.topLevelItem(i)
            if item.text(2) != UNINSTALLED:
                yield item.text(0), item.data(0, PACKAGE)

    def uninstall_plugin(self):
        item = self.plugin_list.currentItem()
        if item is None:
            return
        package = item.data(0, PACKAGE)
        others = [p for p in installer.dependents(package) if p != package]
        text = f"Uninstall {package}? Its data and settings are kept."
        if others:
            text += f"\n\n{', '.join(others)} need{'s' if len(others) == 1 else ''} it, and will fail to start without it."
        if QMessageBox.question(self, "Uninstall a plugin", text) != QMessageBox.Yes:
            return
        dialog = PipDialog(self, f"Uninstall {package}", installer.uninstall_command(package))
        dialog.exec()
        self.refresh_plugins()

    def restart_now(self):
        self.restart_wanted = True
        self.accept()

    def build_environment(self):
        self.env_table = QTableWidget(0, 2)
        self.env_table.setHorizontalHeaderLabels(["Name", "Value"])
        self.env_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.env_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.env_table.verticalHeader().hide()
        self.env_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.value_delegate = MaskedDelegate(self.env_table)
        self.env_table.setItemDelegateForColumn(1, self.value_delegate)
        for name, value in read_env().items():
            self.add_env_row(name, value)
        add = QPushButton("Add")
        add.clicked.connect(lambda: self.add_env_row("", "", edit=True))
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_env_rows)
        show = QCheckBox("Show values")
        show.toggled.connect(self.show_values)
        buttons = QHBoxLayout()
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch(1)
        buttons.addWidget(show)
        self.env_error = QLabel()
        self.env_error.setStyleSheet("color: #d33;")
        note = QLabel(
            f"Saved in {env_path()}, readable only by you, and loaded when mosaic starts; "
            "plugins read them (each plugin's README says which). A variable already set "
            "in the environment mosaic is started from wins over this file."
        )
        note.setWordWrap(True)
        layout = QVBoxLayout()
        layout.addWidget(self.env_table)
        layout.addLayout(buttons)
        layout.addWidget(self.env_error)
        layout.addWidget(note)
        page = QWidget()
        page.setLayout(layout)
        return page

    def add_env_row(self, name, value, edit=False):
        row = self.env_table.rowCount()
        self.env_table.insertRow(row)
        name_item = QTableWidgetItem(name)
        if overridden(name):
            name_item.setToolTip("Set in the environment mosaic was started from: that value is used")
        self.env_table.setItem(row, 0, name_item)
        self.env_table.setItem(row, 1, QTableWidgetItem(value))
        if edit:
            self.env_table.setCurrentCell(row, 0)
            self.env_table.editItem(name_item)

    def remove_env_rows(self):
        for row in sorted({index.row() for index in self.env_table.selectedIndexes()}, reverse=True):
            self.env_table.removeRow(row)

    def show_values(self, shown):
        self.value_delegate.masked = not shown
        self.env_table.viewport().update()

    def env_values(self):
        """The table's values, or raises ValueError naming the first bad name."""
        values = {}
        for row in range(self.env_table.rowCount()):
            name = (self.env_table.item(row, 0) or QTableWidgetItem()).text().strip()
            value = (self.env_table.item(row, 1) or QTableWidgetItem()).text()
            if not name and not value:
                continue
            if not NAME.match(name):
                raise ValueError(f"“{name}” can't be a variable name: letters, digits and _, not first a digit.")
            values[name] = value
        return values

    def accept(self):
        try:
            values = self.env_values()
        except ValueError as error:
            self.tabs.setCurrentIndex(1)
            self.env_error.setText(str(error))
            self.restart_wanted = False
            return
        save_env(values)
        disabled = []
        for i in range(self.plugin_list.topLevelItemCount()):
            item = self.plugin_list.topLevelItem(i)
            if item.checkState(0) == Qt.Unchecked:
                disabled.append(item.text(0))
        self.settings.setValue("plugins/disabled", disabled)
        self.settings.sync()
        for page in self.pages:
            if hasattr(page, "save"):
                page.save()
        super().accept()
        if self.restart_wanted and self.restart is not None:
            QTimer.singleShot(0, self.restart)  # once the dialog is gone


class PipDialog(QDialog):
    """Runs one pip command and shows its output. Without a command, first asks what to
    install, and shows the command before running it."""

    def __init__(self, parent, title, command=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(680, 400)
        self.run = None
        self.succeeded = False
        layout = QVBoxLayout(self)
        self.source = None
        if command is None:
            explain = QLabel(
                "A folder with a plugin's source (installed editable: code changes apply at the "
                "next start), a wheel or source archive, a URL (git+https://…), or a package name."
            )
            explain.setWordWrap(True)
            layout.addWidget(explain)
            row = QHBoxLayout()
            self.source = QLineEdit()
            self.source.setPlaceholderText("Folder, file, URL or package name")
            self.source.textChanged.connect(self.show_command)
            row.addWidget(self.source, 1)
            folder = QPushButton("Folder…")
            folder.clicked.connect(self.choose_folder)
            row.addWidget(folder)
            file = QPushButton("File…")
            file.clicked.connect(self.choose_file)
            row.addWidget(file)
            layout.addLayout(row)
            self.command_label = QLabel()
            self.command_label.setWordWrap(True)
            self.command_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(self.command_label)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.output.setVisible(command is not None)
        layout.addWidget(self.output, 1)
        self.result_label = QLabel()
        layout.addWidget(self.result_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)
        if command is None:
            self.install_button = self.buttons.addButton("Install", QDialogButtonBox.AcceptRole)
            self.install_button.clicked.connect(self.install)
            self.install_button.setEnabled(False)
        layout.addWidget(self.buttons)
        if command is None:
            layout.addStretch(0)
            self.show_command("")
        else:
            QTimer.singleShot(0, lambda: self.start(command))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "A plugin's folder")
        if folder:
            self.source.setText(folder)

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "A plugin's package", "", "Packages (*.whl *.tar.gz *.zip)")
        if path:
            self.source.setText(path)

    def show_command(self, text):
        if not text.strip():
            self.command_label.setText("")
            self.install_button.setEnabled(False)
            return
        try:
            command = installer.install_command(text)
        except ValueError as error:
            self.command_label.setText(f"<span style='color:#d33'>{html.escape(str(error), quote=False)}</span>")
            self.install_button.setEnabled(False)
            return
        shown = " ".join(command[command.index("install"):])
        self.command_label.setText(f"Runs: <code>pip {html.escape(shown, quote=False)}</code>")
        self.install_button.setEnabled(self.run is None or not self.run.running())

    def install(self):
        try:
            command = installer.install_command(self.source.text())
        except ValueError:
            return
        self.start(command)

    def start(self, command):
        self.output.show()
        self.output.clear()
        self.result_label.setText("Running…")
        if self.source is not None:
            self.source.setEnabled(False)
            self.install_button.setEnabled(False)
        self.buttons.button(QDialogButtonBox.Close).setEnabled(False)
        self.run = installer.PipRun(command, self)
        self.run.output.connect(self.append)
        self.run.finished.connect(self.done_running)
        self.run.start()

    def append(self, text):
        self.output.moveCursor(self.output.textCursor().MoveOperation.End)
        self.output.insertPlainText(text)
        self.output.ensureCursorVisible()

    def done_running(self, ok):
        self.succeeded = self.succeeded or ok
        self.result_label.setText("Done." if ok else "<span style='color:#d33'>pip failed: see above.</span>")
        self.buttons.button(QDialogButtonBox.Close).setEnabled(True)
        if self.source is not None:
            self.source.setEnabled(True)
            self.show_command(self.source.text())

    def reject(self):
        if self.run is not None and self.run.running():
            return  # pip would leave a half-installed package
        super().reject()

