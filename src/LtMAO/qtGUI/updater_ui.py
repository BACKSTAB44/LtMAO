"""GUI side of the self-updater: startup check, popup, settings, apply-on-exit.

All network and disk work happens on worker threads; Qt widgets are only
touched on the GUI thread through queued signals.
"""
import os

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QPushButton

from .. import setting, updater
from . import helper

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

KEY_CHECK = 'updater.check_updates'      # default: on
KEY_AUTO = 'updater.auto_update'         # default: off
KEY_DONT_ASK = 'updater.dont_ask_again'  # default: off

qtwidgets = None          # set by qtGUI before use
_bridge = None
_state = {'hook_installed': False, 'pending': None}


def check_enabled():
    return bool(setting.get(KEY_CHECK, True))


def auto_enabled():
    return bool(setting.get(KEY_AUTO, False))


def set_check_enabled(enabled):
    setting.set(KEY_CHECK, bool(enabled))
    if enabled:
        # Turning checks back on also undoes "Don't ask me again".
        setting.set(KEY_DONT_ASK, False)
    setting.save()


def set_auto_enabled(enabled):
    setting.set(KEY_AUTO, bool(enabled))
    setting.save()


def update_pending():
    """True when a verified update will be installed as LtMAO closes."""
    return _state['pending'] is not None


# ------------------------------------------------------------------ bridge

class UpdateBridge(QObject):
    available = Signal(str, str)     # current version, new version
    restart_now = Signal()           # staged update is ready: install and restart
    message = Signal(str, str)       # title, text
    up_to_date = Signal(str)         # version; manual check only
    ask_repair = Signal()            # manual check, nothing new: offer to repair
    install_hook = Signal()          # connect apply-on-exit (must run on the GUI thread)

    def __init__(self):
        super().__init__()
        queued = Qt.ConnectionType.QueuedConnection
        self.available.connect(self.on_available, queued)
        self.restart_now.connect(self.on_restart_now, queued)
        self.message.connect(self.on_message, queued)
        self.up_to_date.connect(self.on_up_to_date, queued)
        self.ask_repair.connect(self.on_ask_repair, queued)
        self.install_hook.connect(self.on_install_hook, queued)

    def _parent(self):
        return getattr(qtwidgets, 'main_window', None)

    @Slot(str, str)
    def on_available(self, current, new):
        choice = ask_update_dialog(self._parent(), current, new)
        if choice == 'update':
            start_update(repair=False)
        elif choice == 'never':
            setting.set(KEY_DONT_ASK, True)
            setting.save()
            print('updater: Update popups are off. Re-enable "Check for updates" in Settings.')

    @Slot()
    def on_install_hook(self):
        if not _state['hook_installed']:
            _state['hook_installed'] = True
            qtwidgets.app.aboutToQuit.connect(apply_pending)

    @Slot()
    def on_restart_now(self):
        install_and_quit()

    @Slot(str, str)
    def on_message(self, title, text):
        box = QMessageBox(self._parent())
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(text)
        box.exec()

    @Slot(str)
    def on_up_to_date(self, version):
        box = QMessageBox(self._parent())
        box.setWindowTitle('LtMAO is up to date')
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f'You already have the latest version ({version}).')
        box.exec()

    @Slot()
    def on_ask_repair(self):
        reply = QMessageBox.question(
            self._parent(), 'LtMAO is up to date',
            'You already have the latest version.\n\n'
            'Do you want to verify all files and re-download any that are '
            'missing or damaged?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            start_update(repair=True)


def init(qtwidgets_keeper):
    global qtwidgets, _bridge
    qtwidgets = qtwidgets_keeper
    if _bridge is None:
        _bridge = UpdateBridge()


# ------------------------------------------------------------------ dialog

def ask_update_dialog(parent, current, new):
    """LtMAO-styled popup. Returns 'update', 'later' or 'never'."""
    accent = getattr(qtwidgets, 'accent_color', 'rgb(255, 255, 255)')
    box = QMessageBox(parent)
    box.setWindowTitle('LtMAO update')
    box.setIcon(QMessageBox.Icon.Information)
    box.setText(f'🆕 A new version of LtMAO is available: {new}')
    box.setInformativeText(
        f'You are using version {current}.\n\n'
        'Updating downloads only the files that changed and restarts LtMAO '
        'when it is done. Your settings and hashes are kept.\n\n'
        'Do you want to update now?'
    )

    def make(text, color):
        button = QPushButton(text)
        button.setMinimumHeight(30)
        button.setStyleSheet(
            f'color: white; background-color: {color}; '
            f'border-bottom: 2px solid {accent};'
        )
        return button

    update_button = make('✅ Update now', 'rgb(0, 160, 0)')
    later_button = make('⏳ Later', 'rgb(70, 70, 70)')
    never_button = make("🚫 Don't ask me again", 'rgb(170, 0, 0)')
    box.addButton(update_button, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(later_button, QMessageBox.ButtonRole.RejectRole)
    box.addButton(never_button, QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(update_button)
    box.setEscapeButton(later_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked is update_button:
        return 'update'
    if clicked is never_button:
        return 'never'
    return 'later'


# ----------------------------------------------------------------- workflow

def _log(text):
    print(f'updater: {text}')


def _stage(repair):
    """Worker body: download and verify an update. Returns the release or None."""
    release, directory = updater.prepare_update(
        ROOT_DIR, repair=repair, progress=_log
    )
    if directory is None:
        return release, False
    _state['pending'] = (release, directory)
    return release, True


def startup_check():
    """Run once after the main window appears (worker thread)."""
    if not check_enabled():
        return
    if updater.is_git_checkout(ROOT_DIR):
        return
    local = updater.read_version(ROOT_DIR)
    if not local:
        return
    try:
        remote = updater.remote_branch_version()
    except Exception as error:
        _log(f'Could not check for updates: {error}')
        return
    if not remote or remote == local:
        # An update downloaded earlier (auto-update) may still be waiting.
        _resume_pending_if_any()
        return

    _log(f'New version available: {remote} (installed: {local}).')
    qtwidgets.version_bridge.title_ready.emit(
        f' LtMAO-nxt V{local} - New version available: {remote}'
    )
    if auto_enabled():
        try:
            release, staged = _stage(repair=False)
        except Exception as error:
            _log(f'Automatic update failed: {error}')
            return
        if staged:
            _log(f'Version {release.version} downloaded. '
                 'It will be installed when you close LtMAO.')
            _install_quit_hook()
        return
    if setting.get(KEY_DONT_ASK, False):
        return
    _bridge.available.emit(local, remote)


def _resume_pending_if_any():
    if not auto_enabled():
        return
    found = updater.find_ready_update(ROOT_DIR)
    if found and found[0].version != updater.read_version(ROOT_DIR):
        _state['pending'] = found
        _install_quit_hook()


def manual_check():
    """The "Check for updates" button: ignores the on/off and "don't ask" flags."""
    def work():
        if updater.is_git_checkout(ROOT_DIR):
            _bridge.message.emit(
                'LtMAO update',
                'This LtMAO is a git checkout. Update it with "git pull".',
            )
            return
        local = updater.read_version(ROOT_DIR)
        try:
            remote = updater.remote_branch_version()
        except Exception as error:
            _log(f'Could not check for updates: {error}')
            _bridge.message.emit('LtMAO update', f'Could not check for updates:\n{error}')
            return
        if remote == local:
            _bridge.ask_repair.emit()
        else:
            _bridge.available.emit(local, remote)

    helper.SafeThread.start('update_check', work)


def start_update(repair):
    def work():
        try:
            release, staged = _stage(repair)
        except Exception as error:
            _log(f'Update failed: {error}')
            _bridge.message.emit(
                'LtMAO update failed',
                f'The update could not be downloaded:\n{error}\n\n'
                'Nothing was changed. You can try again later.',
            )
            return
        if not staged:
            _log('Nothing to update.')
            _bridge.up_to_date.emit(release.version)
            return
        _log(f'Version {release.version} is ready. Restarting LtMAO to install it...')
        _bridge.restart_now.emit()

    helper.SafeThread.start('update_ltmao', work)


def install_and_quit():
    """Hand the staged update to the helper and close LtMAO."""
    if apply_pending():
        qtwidgets.app.quit()


def apply_pending():
    """Launch the helper that installs the staged update once we exit."""
    pending = _state['pending']
    if pending is None:
        return False
    release, directory = pending
    try:
        updater.launch_apply_helper(ROOT_DIR, directory, release.version)
    except Exception as error:
        _log(f'Could not start the update installer: {error}')
        return False
    _state['pending'] = None
    return True


def _install_quit_hook():
    """Install a staged update when LtMAO closes (automatic updates)."""
    _bridge.install_hook.emit()
