"""GUI side of the self-updater: startup check, popup, settings, apply-on-exit.

All network and disk work happens on worker threads; Qt widgets are only
touched on the GUI thread through queued signals.
"""
import os
import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QPushButton

from .. import setting, updater
from . import helper

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

KEY_CHECK = 'updater.check_updates'      # default: on
KEY_AUTO = 'updater.auto_update'         # default: off

qtwidgets = None          # set by qtGUI before use
_bridge = None
_state = {'pending': None}
_preparation_lock = threading.Lock()
_preparations = {}


class _ReleasePreparation:
    def __init__(self, head):
        self.head = head
        self.ready = threading.Event()
        self.result = None
        self.error = None


def _begin_release_preparation(head):
    """Resolve release metadata in the background while the popup is visible."""
    if not head:
        return None

    with _preparation_lock:
        existing = _preparations.get(head)
        if existing is not None and (
            not existing.ready.is_set() or existing.error is None
        ):
            return existing

        preparation = _ReleasePreparation(head)
        _preparations[head] = preparation

        # Keep only the active head and any in-flight older preparation.
        for old_head, old in list(_preparations.items()):
            if old_head != head and old.ready.is_set():
                del _preparations[old_head]

    def work():
        try:
            preparation.result = updater.find_release(head=head)
            try:
                # Compare the local files now as well; the hashes are cached,
                # so "Update now" does not have to read them again.
                updater.local_blob_hashes(ROOT_DIR, sorted(preparation.result[1]))
            except Exception:
                pass  # the update itself compares them again
        except Exception as error:
            preparation.error = error
        finally:
            preparation.ready.set()

    try:
        worker = threading.Thread(
            target=work,
            name='ltmao-release-preparation',
            daemon=True,
        )
        worker.start()
    except Exception as error:
        preparation.error = error
        preparation.ready.set()

    return preparation


def check_enabled():
    return bool(setting.get(KEY_CHECK, True))


def auto_enabled():
    return bool(setting.get(KEY_AUTO, False))


def set_check_enabled(enabled):
    setting.set(KEY_CHECK, bool(enabled))
    setting.save()


def set_auto_enabled(enabled):
    setting.set(KEY_AUTO, bool(enabled))
    setting.save()


def update_pending():
    """True when a verified update is staged and ready to install."""
    return _state['pending'] is not None


# ------------------------------------------------------------------ bridge

class UpdateBridge(QObject):
    available = Signal(str, str, str)  # current version, new version, branch SHA
    restart_now = Signal()           # staged update is ready: install and restart
    message = Signal(str, str)       # title, text
    up_to_date = Signal(str)         # version; manual check only
    ask_repair = Signal()            # manual check, nothing new: offer to repair

    def __init__(self):
        super().__init__()
        queued = Qt.ConnectionType.QueuedConnection
        self.available.connect(self.on_available, queued)
        self.restart_now.connect(self.on_restart_now, queued)
        self.message.connect(self.on_message, queued)
        self.up_to_date.connect(self.on_up_to_date, queued)
        self.ask_repair.connect(self.on_ask_repair, queued)

    def _parent(self):
        return getattr(qtwidgets, 'main_window', None)

    @Slot(str, str, str)
    def on_available(self, current, new, head):
        # Resolve the release commit and filtered file list while the popup is
        # visible. If the user clicks immediately, the staging worker waits for
        # this preparation rather than repeating the network lookup.
        preparation = _begin_release_preparation(head)

        # Automatic mode takes the exact same action as the popup's Update now
        # button, without displaying the dialog.
        if auto_enabled():
            start_update(repair=False, preparation=preparation)
            return

        # The update notification must never be hidden behind a minimized or
        # tray-hidden main window. Restore and foreground LtMAO first, then
        # show the parented update dialog.
        parent = self._parent()
        if parent is not None:
            parent.restore_from_tray()

        choice = ask_update_dialog(parent, current, new)
        if choice == 'update':
            start_update(repair=False, preparation=preparation)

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
    """LtMAO-styled popup. Returns 'update' or 'later'."""
    accent = getattr(qtwidgets, 'accent_color', 'rgb(255, 255, 255)')
    box = QMessageBox(parent)
    box.setWindowTitle('LtMAO update')
    box.setIcon(QMessageBox.Icon.Information)
    box.setText(f'🆕 New version available: {new}')
    box.setInformativeText(
        f'Your settings will be kept.\n\n'
        'Do you want to update?'
    )

    def make(text, color):
        button = QPushButton(text)
        button.setMinimumHeight(30)
        button.setStyleSheet(
            f'color: white; background-color: {color}; '
            f'border-bottom: 2px solid {accent};'
        )
        return button

    update_button = make('✅ Update now', 'rgb(0, 140, 5)')
    later_button = make('⏳ Later', 'rgb(70, 70, 70)')
    box.addButton(update_button, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(later_button, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(update_button)
    box.setEscapeButton(later_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked is update_button:
        return 'update'
    return 'later'


# ----------------------------------------------------------------- workflow

def _log(text):
    print(f'updater: {text}')


def _stage(repair, preparation=None):
    """Download and verify an update, reusing pre-resolved release metadata."""
    prepared = None
    if not repair and preparation is not None:
        if not preparation.ready.is_set():
            _log('Waiting for release information to finish preparing...')
        preparation.ready.wait()
        if preparation.error is not None:
            raise preparation.error
        if preparation.result is None:
            raise updater.UpdateError('Could not prepare the release information.')
        prepared = preparation.result

    release, directory = updater.prepare_update(
        ROOT_DIR,
        repair=repair,
        progress=_log,
        prepared=prepared,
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
        # Resolve the live branch SHA, then read version from that immutable
        # commit so a stale raw branch-cache can never trigger a false popup.
        head, remote = updater.remote_branch_state()
    except Exception as error:
        _log(f'Could not check for updates: {error}')
        return
    if not remote or remote == local:
        # An update downloaded earlier (auto-update) may still be waiting.
        _resume_pending_if_any()
        return

    _log(f'New version available: {remote}')
    qtwidgets.version_bridge.title_ready.emit(
        f' LtMAO-nxt V{local} - New version available: {remote}'
    )
    _bridge.available.emit(local, remote, head)


def _resume_pending_if_any():
    if not auto_enabled():
        return
    found = updater.find_ready_update(ROOT_DIR)
    if found and found[0].version != updater.read_version(ROOT_DIR):
        _state['pending'] = found
        _log(f'Resuming ready automatic update to {found[0].version}. Restarting now...')
        _bridge.restart_now.emit()


def manual_check():
    """The "Check for updates" button: ignores the automatic-check setting."""
    def work():
        if updater.is_git_checkout(ROOT_DIR):
            _bridge.message.emit(
                'LtMAO update',
                'This LtMAO is a git checkout. Update it with "git pull".',
            )
            return
        local = updater.read_version(ROOT_DIR)
        try:
            head, remote = updater.remote_branch_state()
        except Exception as error:
            _log(f'Could not check for updates: {error}')
            _bridge.message.emit('LtMAO update', f'Could not check for updates:\n{error}')
            return
        if remote == local:
            _bridge.ask_repair.emit()
        else:
            _bridge.available.emit(local, remote, head)

    helper.SafeThread.start('update_check', work)


def start_update(repair, preparation=None):
    def work():
        try:
            release, staged = _stage(repair, preparation)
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
    with helper.closing() as ok:
        if not ok:
            _log('Restart cancelled. Use "Restart LtMAO" in Settings to install the update.')
        elif apply_pending():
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


