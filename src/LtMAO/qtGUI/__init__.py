import builtins

from PySide6.QtCore import (
    Qt,
    QSize,
    QTimer,
    QObject,
    Signal,
    Slot,
    QCoreApplication,
)
from PySide6.QtGui import (
    QFont,
    QPixmap,
    QImage,
    QIcon,
    QColor,
    QBrush,
    QPalette,
    QShortcut,
    QKeySequence,
)
    
from PySide6.QtWidgets import (
    QApplication, 
    QMainWindow, 
    QWidget, 
    QBoxLayout,
    QVBoxLayout, 
    QHBoxLayout,
    QLabel,
    QStatusBar,
    QToolButton, 
    QSystemTrayIcon,
    QSizePolicy,
    QMessageBox,
)

# PySide6 wraps __import__ to support `from __feature__ import ...`, which LtMAO
# does not use. The wrapper reads, and keeps in memory, the whole source file of
# every module imported after it: ~9 MB and extra disk reads while launching.
if getattr(builtins.__import__, '__name__', '') == '__feature_import__':
    builtins.__import__ = builtins.__orig_import__

from . import helper, log, window_frame

# The control module imports every tool page's widget classes. Load it only
# after QApplication exists and main-window construction has started.
from .. import setting
import os
import threading

qtwidgets = helper.Keeper()


def cleanup_bnk_tool():
    """Stop BNK audio playback and remove its temporary cache on exit."""
    # Also covers quitting without a close event (from the tray).
    window = getattr(qtwidgets, 'main_window', None)
    if window is not None:
        window.save_state()

    inspector = getattr(qtwidgets, 'inspector', None)
    qtwidgets.inspector = None

    # Do not import the BNK audio dependencies just to clean an unused cache.
    import sys
    bnk_tool_module = sys.modules.get(f'{__package__.rsplit(".", 1)[0]}.bnk_tool')
    if bnk_tool_module is not None:
        bnk_tool_module.Inspector.cleanup(inspector)
    else:
        from shutil import rmtree
        rmtree('./pref/bnk_tool', ignore_errors=True)


class ChangelogBridge(QObject):
    text_ready = Signal(str)

    def __init__(self):
        super().__init__()
        self.text_ready.connect(self.apply_text, Qt.ConnectionType.QueuedConnection)

    @Slot(str)
    def apply_text(self, text):
        # This slot runs on the GUI thread, even when emitted by the sync worker.
        qtwidgets.changelog_text = text
        changelog = getattr(qtwidgets, 'changelog', None)
        if changelog is not None:
            changelog.setPlainText(text)

class VersionBridge(QObject):
    title_ready = Signal(str)

    def __init__(self):
        super().__init__()
        self.title_ready.connect(self.apply_title, Qt.ConnectionType.QueuedConnection)

    @Slot(str)
    def apply_title(self, title):
        # QWidget updates must always happen on the GUI thread.
        label = getattr(qtwidgets, 'title_label', None)
        if label is not None:
            label.setText(title)


class UpdaterImportBridge(QObject):
    """Import updater code off the startup path, then start its check after show."""
    ready = Signal(object, str)
    startup_check_finished = Signal()

    def __init__(self):
        super().__init__()
        self.ready.connect(
            self._on_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        self.startup_check_finished.connect(
            self._run_deferred_manual_check,
            Qt.ConnectionType.QueuedConnection,
        )
        self.module = None
        self.error = ''
        self.window_is_visible = False
        self.started = False
        self.manual_check_requested = False

    def preload(self):
        def load_module():
            try:
                from importlib import import_module
                module = import_module(f'{__package__}.updater_ui')
                self.ready.emit(module, '')
            except Exception as error:
                self.ready.emit(
                    None, f'{type(error).__name__}: {error}'
                )

        try:
            threading.Thread(
                target=load_module,
                name='ltmao-updater-import',
                daemon=True,
            ).start()
        except Exception as error:
            self.error = f'{type(error).__name__}: {error}'

    def mark_window_visible(self):
        self.window_is_visible = True
        self._start_check_if_ready()

    def request_manual_check(self):
        """Run a manual update check after any startup check has finished."""
        self.manual_check_requested = True
        self._run_deferred_manual_check()

    @Slot()
    def _run_deferred_manual_check(self):
        if not self.manual_check_requested or not self.started:
            return

        if self.error:
            self.manual_check_requested = False
            QMessageBox.warning(
                getattr(qtwidgets, 'main_window', None),
                'LtMAO update',
                f'Could not load the updater:\n{self.error}',
            )
            return

        if self.module is None:
            return

        # The startup and manual checks must not run together; otherwise they
        # could show duplicate update dialogs for the same release.
        worker = helper.SafeThread.cached.get('check_updates')
        if worker is not None and worker.is_alive():
            return

        self.manual_check_requested = False
        try:
            self.module.manual_check()
        except Exception as error:
            print(f'updater: Error: Could not start manual update check: {error}')
            QMessageBox.warning(
                getattr(qtwidgets, 'main_window', None),
                'LtMAO update',
                f'Could not start the update check:\n{error}',
            )

    @Slot(object, str)
    def _on_ready(self, module, error):
        self.module = module
        self.error = error
        self._start_check_if_ready()

    def _start_check_if_ready(self):
        if not self.window_is_visible or self.started:
            return
        if self.error:
            self.started = True
            print(f'updater: Error: Could not load updater UI: {self.error}')
            self._run_deferred_manual_check()
            return
        if self.module is None:
            return

        self.started = True
        try:
            self.module.init(qtwidgets)
            started = helper.SafeThread.start(
                'check_updates',
                self.module.startup_check,
                on_finished=self.startup_check_finished.emit,
            )
            if not started:
                self.startup_check_finished.emit()
            self._run_deferred_manual_check()
        except Exception as error:
            self.error = f'{type(error).__name__}: {error}'
            print(f'updater: Error: Could not start update check: {self.error}')
            self._run_deferred_manual_check()


class HashUpdateBridge(QObject):
    finished = Signal()

    def __init__(self, button):
        super().__init__(button)
        self.button = button
        self.finished.connect(
            self.enable_button,
            Qt.ConnectionType.QueuedConnection,
        )

    @Slot()
    def enable_button(self):
        # The sync runs on a worker; re-enable the button on the GUI thread.
        self.button.setEnabled(True)

# main
def show(on_shown=None):
    """Build and run the GUI, calling on_shown once the log panel is connected."""
    build_app(on_shown)

# utils
def read_background_rgba(path):
    """Decode the theme image before the main window is shown."""
    from PIL import Image

    with Image.open(path) as source:
        rgba = source.convert('RGBA')
        return rgba.width, rgba.height, rgba.tobytes()


def load_theme_pixmap(path):
    """Load the complete background before showing the window, avoiding extra copies."""
    # Qt can load WebP directly on builds with its image-format plugin. This
    # avoids Pillow conversion and multiple full-image memory copies.
    pixmap = QPixmap(path)
    if not pixmap.isNull():
        return pixmap

    # Keep the Pillow path as a compatibility fallback for builds without
    # Qt's WebP image-format support.
    width, height, pixels = read_background_rgba(path)
    image = QImage(
        pixels,
        width,
        height,
        width * 4,
        QImage.Format.Format_RGBA8888,
    ).copy()
    pixmap = QPixmap.fromImage(image)
    if pixmap.isNull():
        raise RuntimeError(f'Could not decode GUI background: {path}')
    return pixmap


def setup_application_style(app):
    """Use Qt's built-in Fusion style and a fixed dark palette instead of QDarkTheme."""
    app.setStyle('Fusion')

    accent = QColor(178, 62, 128)
    text = QColor(230, 230, 230)
    muted = QColor(145, 145, 145)
    palette = QPalette()
    colors = {
        QPalette.ColorRole.Window: QColor(35, 35, 35),
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: QColor(24, 24, 24),
        QPalette.ColorRole.AlternateBase: QColor(43, 43, 43),
        QPalette.ColorRole.ToolTipBase: QColor(32, 32, 32),
        QPalette.ColorRole.ToolTipText: text,
        QPalette.ColorRole.Text: text,
        QPalette.ColorRole.Button: QColor(38, 38, 38),
        QPalette.ColorRole.ButtonText: text,
        QPalette.ColorRole.BrightText: QColor(255, 0, 0),
        QPalette.ColorRole.Link: accent,
        QPalette.ColorRole.Highlight: accent,
        QPalette.ColorRole.HighlightedText: QColor(255, 255, 255),
        QPalette.ColorRole.PlaceholderText: muted,
    }
    for role, color in colors.items():
        palette.setColor(role, color)

    disabled = QColor(125, 125, 125)
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.PlaceholderText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, disabled)

    app.setPalette(palette)


def set_font():
    # The old custom font file is not bundled. Set the existing fallback directly.
    qtwidgets.app.setFont(QFont('Consolas', weight=14))

def init_theme():
    # LtMAO ships one fixed theme: raora.
    theme_dir = './res/themes/raora'
    app_icon = f'{theme_dir}/appicon.ico'
    theme_paths = {
        # Shared by the main window, taskbar, tray icon, and launch shortcut.
        'background': f'{theme_dir}/background.png',
        'titlebaricon': f'{theme_dir}/titlebaricon.png',
        'appicon': app_icon
    }

    # Fixed raora-theme accent sampled to match the legacy Hai UI.
    # Keep this constant to avoid image sampling and extra startup work.
    r, g, b = 181, 75, 155
    qtwidgets.accent_color = f'rgb({r}, {g}, {b})'
    qtwidgets.accent_brush = QBrush(QColor(r, g, b))
    # stylesheets
    qtwidgets.window_stylesheet = f"""
        QWidget {{
            background-color: rgba(0, 0, 0, 127);        
        }}  
        QLabel {{
            background-color: transparent;
        }}  
        QScrollBar:handle {{
            background-color: {qtwidgets.accent_color}; 
        }}
        /* Compact, rounded HAI-style scrollbars; stylesheet-only, no custom
           widget, animation, timer, or per-frame work. */
        QScrollBar:vertical {{
            width: 8px;
            background: transparent;
            border: none;
            margin: 0px;
        }}
        QScrollBar::handle:vertical {{
            background-color: {qtwidgets.accent_color};
            min-height: 20px;
            border: none;
            border-radius: 4px;
        }}
        QScrollBar::add-line:vertical,
        QScrollBar::sub-line:vertical {{
            height: 0px;
            border: none;
        }}
        QScrollBar::add-page:vertical,
        QScrollBar::sub-page:vertical {{
            background: transparent;
        }}
        QScrollBar:horizontal {{
            height: 8px;
            background: transparent;
            border: none;
            margin: 0px;
        }}
        QScrollBar::handle:horizontal {{
            background-color: {qtwidgets.accent_color};
            min-width: 20px;
            border: none;
            border-radius: 4px;
        }}
        QScrollBar::add-line:horizontal,
        QScrollBar::sub-line:horizontal {{
            width: 0px;
            border: none;
        }}
        QScrollBar::add-page:horizontal,
        QScrollBar::sub-page:horizontal {{
            background: transparent;
        }}
        QScrollArea {{
            border: none;
            background-color: transparent;
        }}         
        QToolButton {{
            min-height: 30;
            color: white;
            background-color: rgba(0, 0, 0, 127);
            border: none;
            border-bottom: 2px solid {qtwidgets.accent_color};
            padding: 4px;
        }}
        QToolButton:hover {{
            color: white;
            background-color: {qtwidgets.accent_color};
        }}
        QToolButton:checked {{
            color: white;
            background-color: {qtwidgets.accent_color};
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
        QToolButton#titlebarWindowControl {{
            color: palette(button-text);
            background-color: rgba(0, 0, 0, 127);
            border: none;
            padding: 0px;
        }}
        QToolButton#titlebarWindowControl:hover {{
            background-color: {qtwidgets.accent_color};
        }}
        QToolButton#statusBarActionButton {{
            border-bottom: none;
        }}
        QToolButton#statusBarActionButton:checked {{
            border-bottom: none;
        }}
        QToolButton#titlebarWindowControl:checked {{
            background-color: {qtwidgets.accent_color};
        }}
        QCheckBox {{
            min-height: 30;
            spacing: 8px;
            background-color: rgba(0, 0, 0, 127);
            border-top: 2px solid transparent;
            border-bottom: 2px solid transparent;
        }}
        QCheckBox::indicator {{
            width: 14px;
            height: 14px;
        }}
        QCheckBox::indicator:checked {{
            image: url(./res/ui/checkbox-checked.svg);
        }}
        QCheckBox:hover {{
            border-bottom-color: {qtwidgets.accent_color};
        }} 
        QLineEdit, QPlainTextEdit, QTextEdit {{
            border: 1px solid rgb(65, 65, 65);
        }}
        QLineEdit {{
            min-height: 30;
            selection-background-color: {qtwidgets.accent_color};
        }}
        QLineEdit:focus {{
            border-color: {qtwidgets.accent_color};  
        }}
        QPlainTextEdit {{
            selection-background-color: {qtwidgets.accent_color};
        }}
        QPlainTextEdit:focus {{
            border-color: {qtwidgets.accent_color};  
        }}
        QComboBox:hover, QComboBox:selected, QComboBox:on {{
            border-color: {qtwidgets.accent_color};
        }}
        QComboBox QAbstractItemView {{
            border-color: {qtwidgets.accent_color};
        }}
        QComboBox QAbstractItemView:item:hover, QComboBox QAbstractItemView:item:selected {{
            background-color: {qtwidgets.accent_color};    
        }}
        QTabWidget:pane {{
            border: none;
        }}   
        QTabWidget:tab-bar {{
            background-color: rgba(0, 0, 0, 127);        
        }}    
        QTabBar:tab {{
            min-height: 30;
            min-width: 120;
            background-color: rgba(0, 0, 0, 127);        
        }}
        QTabBar:tab:selected {{
            color: #ffffff;
            border-bottom-color: {qtwidgets.accent_color};
            background-color: {qtwidgets.accent_color};
        }}
        QTabBar:scroller {{
            width: 50px; 
        }}
        QTableView {{
            selection-background-color: {qtwidgets.accent_color};
        }}
        QHeaderView:section {{
            background-color: transparent;
        }}
        QTableView QTableCornerButton::section {{
            background-color: rgba(0, 0, 0, 127);  
        }}
        QHeaderView:section:checked {{
            color: #ffffff;
            background-color: {qtwidgets.accent_color};
        }}
        QTreeView:item:selected  {{
            background-color: {qtwidgets.accent_color};
        }}
        QTreeView::item:hover {{
            background-color: {qtwidgets.accent_color};
        }}
        /* WINLT paints option-row fills and outlines in its tree viewport,
           so the embedded checkbox widgets remain background-transparent. */
        QTreeWidget#winLTContextTree::item:hover {{
            background-color: transparent;
        }}
        QCheckBox#winLTContextCheckBox {{
            background-color: transparent;
        }}
        QCheckBox#winLTContextCheckBox:hover {{
            /* The tree paints the complete hover outline in one pass. */
            border-bottom-color: transparent;
        }}
        QToolTip {{
            background-color: rgba(0, 0, 0, 127);
            border: none;   
        }}
        QSlider:handle {{
            background-color: {qtwidgets.accent_color};
            border: none;
        }}
        QSlider#bnkToolVolumeSlider::handle:horizontal {{
            width: 12px;
            height: 12px;
            margin: -5px 0px;
            border-radius: 6px;
        }}
        QSlider:sub-page {{
            background-color: {qtwidgets.accent_color};
        }}
        QMessageBox {{
            background-color: black;
            border: 2px solid {qtwidgets.accent_color};
        }}
        QDialogButtonBox > QPushButton[text="&Yes"] {{
            min-height: 30;
            color: white;
            background-color: rgb(0, 255, 0);
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
        QDialogButtonBox > QPushButton[text="&No"] {{
            min-height: 30;
            color: white;
            background-color: rgb(255, 0, 0);
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
    """
    qtwidgets.tab_stylesheet = f"""
        QWidget {{
            background-color: transparent;
        }}     
        QToolButton {{
            min-height: 30;
            background-color: rgba(0, 0, 0, 127);
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
        QLabel {{
            background-color: transparent;
        }}
        QLineEdit {{
            min-height: 30;
            background-color: rgba(0, 0, 0, 127);
        }}
        QPlainTextEdit {{
            background-color: rgba(0, 0, 0, 127);
        }}
        QToolButton:hover {{ 
            background-color: {qtwidgets.accent_color}; 
        }}
        QToolButton:checked {{ 
            background-color: {qtwidgets.accent_color}; 
        }}
        QTabBar::tab {{
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
        QComboBox {{
            background-color: rgba(0, 0, 0, 127);
        }}
        QComboBox QAbstractItemView {{
            background-color: rgba(0, 0, 0, 255);
        }}
    """
    return theme_paths

def read_local_version():
    try:
        with open('./version', 'r', encoding='utf-8') as f:
            return f.read().strip()
    except OSError as error:
        print(f'qtGUI: check_version: Could not read local version: {error}')
        return ''


CHANGELOG_CACHE_MAX_AGE = 15 * 60  # refresh at most once every 15 minutes
CHANGELOG_UPDATE_MARKER = './pref/update_completed.txt'

_CHANGELOG_CACHE_LOCK = threading.Lock()
_CHANGELOG_CACHE_STATE = {'loaded': False, 'text': None}


def _cached_changelog_version(text):
    """Return the release version represented by the first cached entry."""
    if not text:
        return ''

    lines = text.splitlines()
    first_index = next(
        (index for index, line in enumerate(lines) if line.strip()),
        None,
    )
    if first_index is None:
        return ''

    first_line = lines[first_index].strip()
    if '] by ' in first_line:
        # Compatibility with the old format: the commit message followed
        # the author line on the next non-empty line.
        for line in lines[first_index + 1:]:
            if line.strip():
                return line.strip()
        return ''

    if first_line.startswith('[') and '] ' in first_line:
        return first_line.split('] ', 1)[1].strip()
    return ''


def _changelog_cache_needs_refresh(text, local_version):
    """Detect an old-format, multi-entry, missing, or outdated cache."""
    if not text:
        return True

    first_line = next(
        (line.strip() for line in text.splitlines() if line.strip()),
        '',
    )
    entry_count = sum(
        line.startswith('[') for line in text.splitlines()
    )
    return (
        '] by ' in first_line
        or entry_count != 1
        or _cached_changelog_version(text) != local_version
    )


def _clear_completed_update_marker():
    """Remove the update notice only when it belongs to this installation."""
    try:
        with open(CHANGELOG_UPDATE_MARKER, 'r', encoding='utf-8') as source:
            marker_version = source.read().strip()
        if marker_version and marker_version == read_local_version():
            os.remove(CHANGELOG_UPDATE_MARKER)
    except OSError:
        pass


def _load_changelog_cache():
    """Load only the local changelog cache; never make a network request."""
    with _CHANGELOG_CACHE_LOCK:
        if not _CHANGELOG_CACHE_STATE['loaded']:
            local_file = './pref/changelog.txt'
            try:
                with open(local_file, 'r', encoding='utf-8') as source:
                    cached_text = source.read()
            except OSError:
                cached_text = None

            _CHANGELOG_CACHE_STATE['text'] = cached_text
            _CHANGELOG_CACHE_STATE['loaded'] = True
            qtwidgets.changelog_bridge.text_ready.emit(
                cached_text
                if cached_text is not None
                else 'Loading changelog from GitHub...'
            )
            print('qtGUI: Finish: Sync changelog.')

        return _CHANGELOG_CACHE_STATE['text']


def _refresh_changelog(force=False):
    """Refresh the remote changelog without holding up the cached display.

    Force bypasses the ETag so an installation update cannot keep displaying
    the previous release merely because its local cache is still young.
    """
    from .. import http_client
    import time

    cached_text = None
    local_file = './pref/changelog.txt'
    etag_file = './pref/changelog_etag.txt'

    try:
        try:
            with open(local_file, 'r', encoding='utf-8') as source:
                cached_text = source.read()
        except OSError:
            cached_text = None

        local_version = read_local_version()
        needs_refresh = _changelog_cache_needs_refresh(
            cached_text,
            local_version,
        )

        # GitHub's path filter returns only commits that changed the root
        # version file, rather than every commit on the branch.
        url = 'https://api.github.com/repos/BACKSTAB44/LtMAO/commits?sha=nxt&path=version&per_page=1'
        headers = {}
        if cached_text is not None and not force and not needs_refresh:
            try:
                with open(etag_file, 'r', encoding='utf-8') as source:
                    etag = source.read().strip()
                if etag:
                    headers['If-None-Match'] = etag
            except OSError:
                pass

        # After an update (or when the cache version differs from the
        # installed version), verify the version file at the returned commit.
        # GitHub's path-filtered commit listing can briefly lag just after a
        # push; never accept that older result or consume the update marker.
        verify_release = bool(local_version and (force or needs_refresh))
        attempts = 4 if verify_release else 1
        commits = None
        response = None

        for attempt in range(attempts):
            request_url = url
            request_headers = headers
            if verify_release:
                # Avoid an intermediary serving the previous path-query result.
                request_url += f'&cache_bust={time.time_ns()}'
                request_headers = {}

            response = http_client.get(
                request_url,
                headers=request_headers,
                timeout=(3, 10),
            )
            if response.status_code == 304:
                if not verify_release and cached_text is not None:
                    return True
                if attempt + 1 < attempts:
                    time.sleep(attempt + 1)
                    continue
                raise RuntimeError(
                    'GitHub did not return a fresh version history during changelog refresh.'
                )

            response.raise_for_status()
            commits = response.json()
            if not verify_release:
                break
            if not commits:
                raise RuntimeError(
                    'GitHub returned no commit that changed the version file.'
                )

            commit_sha = commits[0].get('sha', '')
            if not commit_sha:
                raise RuntimeError(
                    'GitHub returned a version-changing commit without a SHA.'
                )

            version_response = http_client.get(
                f'https://raw.githubusercontent.com/BACKSTAB44/LtMAO/{commit_sha}/version',
                timeout=(3, 10),
            )
            version_response.raise_for_status()
            returned_version = version_response.text.strip()
            if returned_version == local_version:
                break

            if attempt + 1 < attempts:
                print(
                    'get_changelog: GitHub version history has not caught up '
                    f'with installed version {local_version}; retrying.'
                )
                time.sleep(attempt + 1)
            else:
                raise RuntimeError(
                    'GitHub version history is still behind the installed '
                    f'version {local_version}; keeping the previous changelog.'
                )

        entries = []
        for item in commits:
            commit = item['commit']
            date = commit['author']['date'][:10]
            message = commit['message'].strip()
            subject, separator, body = message.partition('\n')

            # Keep the release commit title and body, but omit author and time.
            entry = f'[{date}] {subject.strip()}'
            if separator and body.strip():
                entry += f'\n\n{body.strip()}'
            entries.append(entry)
        full_changelog_text = '\n\n'.join(entries)

        # Replace the cache atomically so an interrupted refresh cannot
        # leave a partially written changelog.
        os.makedirs('./pref', exist_ok=True)
        temporary = local_file + '.tmp'
        with open(temporary, 'w', encoding='utf-8') as output:
            output.write(full_changelog_text)
        os.replace(temporary, local_file)

        # Save the ETag only after the corresponding changelog is safely stored.
        etag = response.headers.get('ETag')
        try:
            if etag:
                temporary = etag_file + '.tmp'
                with open(temporary, 'w', encoding='utf-8') as output:
                    output.write(etag)
                os.replace(temporary, etag_file)
            elif os.path.exists(etag_file):
                os.remove(etag_file)
        except OSError:
            pass

        # Keep the in-memory cache in step with the file. Otherwise a page
        # opened later in this same session could restore the previous release.
        with _CHANGELOG_CACHE_LOCK:
            _CHANGELOG_CACHE_STATE['text'] = full_changelog_text
            _CHANGELOG_CACHE_STATE['loaded'] = True

        # Update the visible page only after the complete new text is ready.
        qtwidgets.changelog_bridge.text_ready.emit(full_changelog_text)
        _clear_completed_update_marker()
        return True

    except Exception as error:
        print(f'get_changelog: Error: {error}; keeping the cached changelog.')
        if cached_text is None:
            qtwidgets.changelog_bridge.text_ready.emit(
                'get_changelog: Error: Download changelog failed, no local changelog to read.'
            )
        return False


def _refresh_changelog_after_update():
    """Refresh once after installing a version, regardless of cache age."""
    local_version = read_local_version()
    try:
        with open(CHANGELOG_UPDATE_MARKER, 'r', encoding='utf-8') as source:
            marker_version = source.read().strip()
    except OSError:
        marker_version = ''

    if marker_version and marker_version != local_version:
        # Ignore a marker left behind by a different installation version.
        try:
            os.remove(CHANGELOG_UPDATE_MARKER)
        except OSError:
            pass
        marker_version = ''

    cached_text = _CHANGELOG_CACHE_STATE['text']
    cache_outdated = (
        cached_text is not None
        and _changelog_cache_needs_refresh(cached_text, local_version)
    )
    if marker_version == local_version or cache_outdated:
        # A failed request leaves the marker (or version mismatch) intact.
        # Retry once in this same background worker so a short GitHub indexing
        # delay does not require the user to restart LtMAO manually.
        if not _refresh_changelog(force=True):
            import time
            time.sleep(5)
            _refresh_changelog(force=True)


def sync_changelog():
    """Refresh the remote changelog only when the Changelog page is opened."""
    import time

    cached_text = _load_changelog_cache()
    local_version = read_local_version()
    needs_refresh = _changelog_cache_needs_refresh(
        cached_text,
        local_version,
    )

    local_file = './pref/changelog.txt'
    if not needs_refresh:
        try:
            cache_age = max(0.0, time.time() - os.path.getmtime(local_file))
        except OSError:
            cache_age = CHANGELOG_CACHE_MAX_AGE + 1

        if cache_age < CHANGELOG_CACHE_MAX_AGE:
            return

    # The potentially slow HTTP request never holds up the cached display.
    helper.SafeThread.start('sync_changelog_refresh', _refresh_changelog)

# events
def prepare_theme():
    set_font()
    qtwidgets.theme_paths = init_theme()
    

def before_main_window():
    global control

    # importlib avoids a package-level name lookup before the submodule exists.
    # Defer tool-page imports until Qt has entered the event loop.
    from importlib import import_module
    control = import_module('.control', __package__)
    control.qtwidgets = qtwidgets

def after_main_window():
    # The log page is created eagerly so logging works from the first frame.
    qtwidgets.log = log.link_main_window(qtwidgets.logbox, qtwidgets.statusbar)

def build_initial_page():
    """Build the saved tool page before the window is first painted, so the
    window opens complete instead of the page popping in afterwards. Its
    modules were imported in the background while Qt started."""
    from .. import launch_prewarm
    launch_prewarm.wait()
    try:
        control.on_page_id_changed(
            True,
            setting.get('qtGUI.page_id', control.all[0].page_id)
        )
    except Exception:
        import traceback
        print('qtGUI: Error: Could not build the first page:')
        traceback.print_exc()

def write_startup_lines(replay_early_output):
    """Put the lines already known at launch into the log panel before the
    window is painted, so they are there as soon as it appears."""
    if replay_early_output is not None:
        replay_early_output()
    try:
        # Only reads the small local cache; no network.
        _load_changelog_cache()
    except Exception as error:
        print(f'qtGUI: Error: Read changelog cache: {error}')
    qtwidgets.log.flush()    # instead of waiting for the flush timer

def after_window_shown():
    # The remaining pages are imported and built later, one per idle tick.
    control.start_background_prepare()

    # An update marker takes precedence over the ordinary 15-minute cache.
    # Also detect a version/cache mismatch if an older updater failed to write
    # the marker. The actual request and file writes stay on a worker thread.
    cached_text = _CHANGELOG_CACHE_STATE['text']
    marker_pending = os.path.isfile(CHANGELOG_UPDATE_MARKER)
    cache_outdated = (
        cached_text is not None
        and _changelog_cache_needs_refresh(
            cached_text,
            getattr(qtwidgets, 'local_version', '') or read_local_version(),
        )
    )
    if marker_pending or cache_outdated:
        refresh_worker = helper.SafeThread.cached.get('sync_changelog_refresh')
        if refresh_worker is None or not refresh_worker.is_alive():
            helper.SafeThread.start(
                'sync_changelog_refresh',
                _refresh_changelog_after_update,
            )

    # on_shown has already launched hash syncing. The updater module is only
    # imported now, so it does not slow down building the window; its check
    # starts as soon as the import is done.
    qtwidgets.updater_import_bridge.preload()
    qtwidgets.updater_import_bridge.mark_window_visible()




# builds
def build_app(on_shown=None):
    # Create the Qt application and schedule imports/layout work after the
    # event loop starts. No splash window or splash image is created.
    qtwidgets.app = app = QApplication([])

    # The native LtMAO.exe host lives one directory above the bundled Python
    # runtime, so Qt's appDirPath no longer points at PySide6's plugin folder.
    # Register the package plugin directory explicitly; the SVG image plugin
    # is required by the checked-checkbox indicator stylesheet.
    import PySide6
    pyside_plugins = os.path.join(
        os.path.dirname(os.path.abspath(PySide6.__file__)),
        'plugins',
    )
    if os.path.isdir(pyside_plugins):
        QCoreApplication.addLibraryPath(pyside_plugins)

    app.aboutToQuit.connect(cleanup_bnk_tool)
    qtwidgets.changelog_text = ''
    qtwidgets.changelog_bridge = ChangelogBridge()
    qtwidgets.version_bridge = VersionBridge()
    qtwidgets.updater_import_bridge = UpdaterImportBridge()
    setup_application_style(app)
    prepare_theme()

    # Keep Qt's application-level identity aligned with the native LtMAO.exe
    # host. This also gives any secondary Qt windows the same application icon.
    app.setApplicationDisplayName('LtMAO')
    app.setWindowIcon(QIcon(qtwidgets.theme_paths['appicon']))

    def create_main_window():
        try:
            before_main_window()

            qtwidgets.main_window = window = window_frame.StandardWindow()
            build_main_window(window)
            after_main_window()
            build_initial_page()
            write_startup_lines(on_shown)

            window.show_restored()
            window.activateWindow()
            after_window_shown()
        except Exception as error:
            import traceback

            details = traceback.format_exc()
            try:
                os.makedirs('./pref', exist_ok=True)
                with open('./pref/startup_error.log', 'w', encoding='utf-8') as output:
                    output.write(details)
            except OSError:
                pass

            QMessageBox.critical(
                getattr(qtwidgets, 'main_window', None),
                'LtMAO-nxt startup error',
                f'{error}\n\nFull details: pref/startup_error.log',
            )
            app.quit()

    # Let Qt enter its event loop before importing the controls and building
    # the window, preserving deferred-construction behavior.
    QTimer.singleShot(0, create_main_window)
    app.exec()

def build_main_window(window: QMainWindow):
    # Read the local version before constructing the title bar, so the first
    # visible frame already includes it. The online check runs independently.
    qtwidgets.local_version = read_local_version()

    window.setWindowIcon(QIcon(qtwidgets.theme_paths['appicon']))
    #window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) this fuck up f3d for some reason
    window.setContentsMargins(0, 0, 0, 0)
    window.setStyleSheet(qtwidgets.window_stylesheet)
    # Decode and attach the current theme background before showing the
    # window, avoiding an empty background frame.
    background_pixmap = load_theme_pixmap(qtwidgets.theme_paths['background'])
    background_widget = QLabel()
    background_widget.setObjectName('backgroundWidget')
    # Otherwise the picture's own size becomes the minimum window size.
    background_widget.setMinimumSize(1, 1)
    background_widget.setPixmap(background_pixmap)
    background_widget.setScaledContents(True)
    layout = QVBoxLayout()
    build_main_layout(background_widget, layout)
    background_widget.setLayout(layout)
    window.setCentralWidget(background_widget)
    # f12
    def take_screenshot():
        screen = window.screen()

        fg = window.frameGeometry()
        pixmap = screen.grabWindow(0, fg.left(), fg.top(), fg.width(), fg.height())
        count = 0
        while True:
            png_file = f'screenshot_{count}.png'
            if os.path.exists(png_file):
                count += 1
            else:
                pixmap.save(png_file, 'png')
                print(f'qtGUI: Finish: Saved {png_file}.')
                break
                
    shortcut = QShortcut(QKeySequence('f12'), window)
    shortcut.activated.connect(take_screenshot)

def build_main_layout(widget: QWidget, layout: QBoxLayout):
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    widget = QWidget()
    hlayout = QHBoxLayout()
    build_title_bar(widget, hlayout)
    widget.setLayout(hlayout)
    layout.addWidget(widget, stretch=5)
    
    widget = QWidget()
    hlayout = QHBoxLayout()
    build_midcontent(widget, hlayout)
    widget.setLayout(hlayout)
    layout.addWidget(widget, stretch=93)

    widget = QWidget()
    hlayout = QHBoxLayout()
    build_status_bar(widget, hlayout)
    widget.setLayout(hlayout)
    layout.addWidget(widget, stretch=2)

    # build controlcontent after both mid content and status bar
    # init tab widgets to change stylesheet mid run
    qtwidgets.tab_widgets = [] 
    # Only the log panel is required before the main window is shown.
    # Every other tool page is lazily constructed when first selected.
    for c in control.all:
        if c.page_id == 100 and not c.built:
            c.build_command(c.content)
            c.built = True

def build_title_bar(widget: QWidget, layout: QBoxLayout):
    widget.setFixedHeight(40)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    # icon
    pixmap = QPixmap(qtwidgets.theme_paths['titlebaricon']).scaled(118, 40, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    qtwidgets.icon_label = icon_label = QLabel(pixmap=pixmap)
    layout.addWidget(icon_label, stretch=3)

    # icon
    version = qtwidgets.local_version
    title = f' LtMAO-nxt V{version}' if version else ' LtMAO-nxt'
    qtwidgets.main_window.setWindowTitle('LtMAO')
    qtwidgets.title_label = title_label = QLabel(title)
    title_label.setStyleSheet('background-color: rgba(0, 0, 0, 127)')
    layout.addWidget(title_label, stretch=100)

    # buttons
    # update hashes
    update_hashes_button = QToolButton()
    update_hashes_button.setText('Update Hashes')
    update_hashes_button.setToolTip(
        'Check CommunityDragon Data for hash updates and download changed tables.'
    )
    update_hashes_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(update_hashes_button, stretch=5)
    qtwidgets.update_hashes_button = update_hashes_button
    qtwidgets.hash_update_bridge = HashUpdateBridge(update_hashes_button)

    def update_hashes_cmd(event=False):
        update_hashes_button.setEnabled(False)

        def check_and_sync():
            from .. import hash_helper
            # Startup path resolution also runs in a worker; repeat the
            # idempotent setup here so a very fast manual click cannot race it.
            hash_helper.init()
            hash_helper.CDTBHashes.sync_all(
                force=True,
                report_up_to_date=True,
            )

        try:
            started = helper.SafeThread.start(
                'hash_helper_update_button',
                check_and_sync,
                on_finished=qtwidgets.hash_update_bridge.finished.emit,
            )
        except Exception:
            update_hashes_button.setEnabled(True)
            raise

        if not started:
            # Another worker already owns the slot; leave the control usable.
            update_hashes_button.setEnabled(True)

    update_hashes_button.clicked.connect(update_hashes_cmd)

    # system tray
    qtwidgets.tray_icon = tray_icon = QSystemTrayIcon()
    tray_icon.setIcon(QIcon(qtwidgets.theme_paths['appicon']))

    def exit_tray_cmd():
        tray_icon.hide()
        qtwidgets.app.quit()

    def show_native_tray_menu():
        """Show a real Windows popup menu owned by Qt's tray callback window."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL('user32', use_last_error=True)

        # Qt 6.8's Windows platform plugin creates this hidden top-level window
        # for Shell_NotifyIcon. Reuse it as the popup owner, matching Qt's own
        # native tray-menu path (SetForegroundWindow + TrackPopupMenu).
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextW.argtypes = (
            wintypes.HWND, wintypes.LPWSTR, ctypes.c_int
        )
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
        user32.EnumWindows.restype = wintypes.BOOL
        owner = []

        def find_tray_window(hwnd, _):
            process_id = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            if process_id.value != os.getpid():
                return True

            title = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, title, len(title))
            if title.value == 'QTrayIconMessageWindow':
                owner.append(hwnd)
                return False
            return True

        callback = callback_type(find_tray_window)
        user32.EnumWindows(callback, 0)
        if not owner:
            print('qtGUI: Error: Could not find the Windows tray owner window.')
            return

        class Point(ctypes.Structure):
            _fields_ = (('x', wintypes.LONG), ('y', wintypes.LONG))

        user32.GetCursorPos.argtypes = (ctypes.POINTER(Point),)
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.CreatePopupMenu.restype = ctypes.c_void_p
        user32.AppendMenuW.argtypes = (
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.c_size_t,
            wintypes.LPCWSTR,
        )
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.TrackPopupMenuEx.argtypes = (
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.INT,
            wintypes.INT,
            wintypes.HWND,
            ctypes.c_void_p,
        )
        user32.TrackPopupMenuEx.restype = wintypes.UINT
        user32.PostMessageW.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.PostMessageW.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = (ctypes.c_void_p,)
        user32.DestroyMenu.restype = wintypes.BOOL

        point = Point()
        if not user32.GetCursorPos(ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())

        menu = user32.CreatePopupMenu()
        if not menu:
            raise ctypes.WinError(ctypes.get_last_error())

        selected = 0
        owner_hwnd = owner[0]
        try:
            # Native Win32 menu: Windows supplies its own current system theme,
            # typography, spacing, hover state, and separator rendering.
            items = (
                (0x0000, 1, 'Show LtMAO'),
                (0x0000, 2, 'Check for Updates'),
                (0x0800, 0, None),  # MF_SEPARATOR
                (0x0000, 3, 'Exit'),
            )
            for flags, command_id, label in items:
                if not user32.AppendMenuW(menu, flags, command_id, label):
                    raise ctypes.WinError(ctypes.get_last_error())

            # TPM_RIGHTBUTTON | TPM_RETURNCMD.
            user32.SetForegroundWindow(owner_hwnd)
            selected = user32.TrackPopupMenuEx(
                menu,
                0x0002 | 0x0100,
                point.x,
                point.y,
                owner_hwnd,
                None,
            )
            # Required by the standard Win32 tray-menu pattern so the menu
            # closes correctly after dismissal, including clicks outside it.
            user32.PostMessageW(owner_hwnd, 0, 0, 0)
        finally:
            user32.DestroyMenu(menu)

        if selected == 1:
            qtwidgets.main_window.restore_from_tray()
        elif selected == 2:
            qtwidgets.updater_import_bridge.request_manual_check()
        elif selected == 3:
            exit_tray_cmd()

    def show_tray_cmd(reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            qtwidgets.main_window.restore_from_tray()
        elif (
            os.name == 'nt'
            and reason == QSystemTrayIcon.ActivationReason.Context
        ):
            try:
                show_native_tray_menu()
            except Exception as error:
                print(f'qtGUI: Error: Could not show tray menu: {error}')

    tray_icon.activated.connect(show_tray_cmd)

    # Non-Windows fallback. On Windows, use TrackPopupMenuEx above so the
    # context menu is a real OS menu rather than a separate Qt popup window.
    if os.name != 'nt':
        from PySide6.QtWidgets import QMenu

        qtwidgets.tray_menu = tray_menu = QMenu()
        tray_menu.addAction(
            'Show LtMAO',
            qtwidgets.main_window.restore_from_tray,
        )
        tray_menu.addAction(
            'Check for Updates',
            qtwidgets.updater_import_bridge.request_manual_check,
        )
        tray_menu.addSeparator()
        tray_menu.addAction('Exit', exit_tray_cmd)
        tray_icon.setContextMenu(tray_menu)

    # minimize
    min_button = QToolButton()
    min_button.setObjectName('titlebarWindowControl')
    min_button.setIcon(window_frame.titlebar_icon('minimize'))
    min_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    def min_button_cmd(event=False):
        # The window handles tray routing for this button and
        # taskbar/system-menu minimization alike.
        qtwidgets.main_window.minimize()

    min_button.clicked.connect(min_button_cmd)
    layout.addWidget(min_button)

    # maximize / restore
    qtwidgets.maximize_button = max_button = QToolButton()
    max_button.setObjectName('titlebarWindowControl')
    max_button.setIcon(window_frame.titlebar_icon('maximize'))
    max_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def toggle_maximize(event=False):
        qtwidgets.main_window.toggle_maximize()

    max_button.clicked.connect(toggle_maximize)
    layout.addWidget(max_button)

    # close
    close_button = QToolButton()
    close_button.setObjectName('titlebarWindowControl')
    close_button.setIcon(window_frame.titlebar_icon('close'))
    close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    close_button.clicked.connect(qtwidgets.app.quit)
    layout.addWidget(close_button)

    # Keep the window controls compact while retaining full-height hover areas.
    for titlebar_button in (
        min_button,
        max_button,
        close_button,
    ):
        titlebar_button.setFixedSize(50, widget.height())
        titlebar_button.setIconSize(QSize(18, 18))
        titlebar_button.setText('')
        titlebar_button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )

    update_hashes_button.setFixedHeight(widget.height())
    update_hashes_button.setSizePolicy(
        QSizePolicy.Policy.Preferred,
        QSizePolicy.Policy.Fixed,
    )

    qtwidgets.main_window.set_title_bar(
        (widget, icon_label, title_label), max_button, tray_icon
    )
    
def build_midcontent(widget: QWidget, layout: QBoxLayout):
    qtwidgets.content_layout = layout
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    widget = QWidget()
    control_layout = QVBoxLayout()
    control_layout.setContentsMargins(0, 0, 0, 0)
    control_layout.setSpacing(0)
    widget.setLayout(control_layout)
    layout.addWidget(widget, stretch=1)
    # build controls
    for c in control.all:
        # create control
        control_button = QToolButton()
        control_button.setText(c.name)
        control_button.setMinimumWidth(120)
        control_button.setCheckable(True)
        c.widget = control_button
        control_button.clicked.connect(lambda event, page_id=c.page_id: control.on_page_id_changed(event, page_id))
        control_layout.addWidget(control_button, stretch=1)
        # Keep tool pages directly in the expanding main layout.
        # This lets each page's fields share the available window space,
        # matching the original LtMAO layout without page-level scrollbars.
        content_widget = QWidget()
        content_widget.setVisible(False)
        c.content = content_widget
        c.container = None
        layout.addWidget(content_widget, stretch=99)
    control_layout.addStretch()
    
def build_status_bar(widget: QWidget, layout: QBoxLayout):
    widget.setFixedHeight(40)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    
    qtwidgets.statusbar = statusbar = QStatusBar(sizeGripEnabled=False)
    content_widget = QWidget()
    content_widget.setVisible(False)
    qtwidgets.content_layout.addWidget(content_widget, stretch=99)
    c = control.Control('', 100, lambda widget: control.build_logbox(widget))
    c.widget = statusbar
    c.content = content_widget
    control.all.append(c)
    def mousePressEvent(event):
        if event.button() == Qt.MouseButton.LeftButton:
            control.on_page_id_changed(True, 100)
        event.accept()
    statusbar.mousePressEvent = mousePressEvent
    layout.addWidget(statusbar, stretch=94)

    changelog_button = QToolButton()
    changelog_button.setObjectName('statusBarActionButton')
    changelog_button.setText('📑 Changelog')
    changelog_button.setCheckable(True)
    content_widget = QWidget()
    content_widget.setVisible(False)
    qtwidgets.content_layout.addWidget(content_widget, stretch=99)
    c = control.Control('', 101, lambda widget: control.build_changelog(widget))
    c.widget = changelog_button
    c.content = content_widget
    control.all.append(c)
    changelog_button.clicked.connect(lambda event, page_id=101: control.on_page_id_changed(event, page_id))
    layout.addWidget(changelog_button, stretch=3)

    setting_button = QToolButton()
    setting_button.setObjectName('statusBarActionButton')
    setting_button.setText('⚙️ Settings')
    setting_button.setCheckable(True)
    content_widget = QWidget()
    content_widget.setVisible(False)
    qtwidgets.content_layout.addWidget(content_widget, stretch=99)
    c = control.Control('', 102, lambda widget: control.build_setting(widget))
    c.widget = setting_button
    c.content = content_widget
    control.all.append(c)
    setting_button.clicked.connect(lambda event, page_id=102: control.on_page_id_changed(event, page_id))
    layout.addWidget(setting_button, stretch=3)
