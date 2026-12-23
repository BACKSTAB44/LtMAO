from PySide6.QtCore import (
    Qt, 
    QEvent,
    QPoint,
    QTimer,
    QObject,
    Signal,
    Slot,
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
    QKeySequence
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

from . import helper, log, updater_ui

# The control module imports every tool page's widget classes. Load it only
# after QApplication exists and main-window construction has started.
from .. import setting
import os.path

qtwidgets = helper.Keeper()


class LtMAOMainWindow(QMainWindow):
    """Frameless main window using Windows' native move, resize, and Snap handling."""

    def changeEvent(self, event):
        super().changeEvent(event)
        handler = getattr(self, 'window_state_change_handler', None)
        if handler is not None:
            handler(event)

    def moveEvent(self, event):
        super().moveEvent(event)
        timer = getattr(qtwidgets, 'window_geometry_save_timer', None)
        if (
            timer is not None
            and self.windowState() == Qt.WindowState.WindowNoState
            and getattr(
                qtwidgets,
                'last_non_minimized_window_state',
                Qt.WindowState.WindowNoState,
            ) == Qt.WindowState.WindowNoState
        ):
            timer.start()

    def _native_titlebar_hit_test(self, screen_x, screen_y):
        """Return a Win32 hit-test code for our custom titlebar and resize edges."""
        local = self.mapFromGlobal(QPoint(screen_x, screen_y))
        width = self.width()
        height = self.height()

        titlebar = getattr(qtwidgets, 'title_bar_widget', None)
        titlebar_height = (
            titlebar.height()
            if titlebar is not None and titlebar.isVisible()
            else 0
        )
        on_titlebar = False
        on_interactive = False

        if titlebar is not None and titlebar.isVisible():
            origin = titlebar.mapToGlobal(QPoint(0, 0))
            title_x = screen_x - origin.x()
            title_y = screen_y - origin.y()
            on_titlebar = (
                0 <= title_x < titlebar.width()
                and 0 <= title_y < titlebar.height()
            )
            if on_titlebar:
                for child in getattr(
                    qtwidgets, 'titlebar_interactive_widgets', ()
                ):
                    if not child.isVisible():
                        continue
                    child_origin = child.mapToGlobal(QPoint(0, 0))
                    if (
                        child_origin.x() <= screen_x < child_origin.x() + child.width()
                        and child_origin.y() <= screen_y < child_origin.y() + child.height()
                    ):
                        on_interactive = True
                        break

        native_state = _native_windows_window_state(self)
        maximized = bool(
            native_state is not None
            and native_state & Qt.WindowState.WindowMaximized
        )
        return native_hit_test_code(
            local.x(),
            local.y(),
            width,
            height,
            titlebar_height=titlebar_height,
            maximized=maximized,
            on_interactive=on_interactive,
        )

    def sync_native_window_state(self):
        """Synchronize Qt's controls with the actual Win32 maximized state."""
        native_state = _native_windows_window_state(self)
        if native_state is None or native_state & Qt.WindowState.WindowMinimized:
            return

        if self.windowState() & Qt.WindowState.WindowFullScreen:
            state = Qt.WindowState.WindowFullScreen
        else:
            state = native_state

        qtwidgets.last_non_minimized_window_state = state
        qtwidgets.restore_state_after_minimize = None
        if state == Qt.WindowState.WindowNoState:
            timer = getattr(qtwidgets, 'window_geometry_save_timer', None)
            if timer is not None:
                timer.start()
        update_maximize_button()

    def nativeEvent(self, event_type, message):
        if os.name == 'nt':
            try:
                import ctypes
                from ctypes import wintypes

                class NativeMessage(ctypes.Structure):
                    _fields_ = (
                        ('hwnd', wintypes.HWND),
                        ('message', wintypes.UINT),
                        ('wParam', wintypes.WPARAM),
                        ('lParam', wintypes.LPARAM),
                        ('time', wintypes.DWORD),
                        ('pt', wintypes.POINT),
                        ('lPrivate', wintypes.DWORD),
                    )

                native_message = ctypes.cast(
                    ctypes.c_void_p(int(message)),
                    ctypes.POINTER(NativeMessage),
                ).contents

                # Keep WS_THICKFRAME for Windows Snap, but make the entire
                # client area frameless so DWM does not paint a white NC edge.
                if native_message.message == 0x0083 and native_message.wParam:
                    return True, 0  # WM_NCCALCSIZE

                if native_message.message == 0x0084:
                    packed = int(native_message.lParam) & 0xFFFFFFFF
                    screen_x = ctypes.c_short(packed & 0xFFFF).value
                    screen_y = ctypes.c_short((packed >> 16) & 0xFFFF).value
                    hit = self._native_titlebar_hit_test(screen_x, screen_y)
                    if hit is not None:
                        return True, hit  # WM_NCHITTEST

                if native_message.message in (0x0005, 0x0047):
                    # WM_SIZE / WM_WINDOWPOSCHANGED: Windows may have changed
                    # the state without going through the rectangle button.
                    QTimer.singleShot(0, self.sync_native_window_state)
            except Exception as error:
                print(
                    'qtGUI: Warning: Native window integration failed: '
                    f'{error}'
                )

        return super().nativeEvent(event_type, message)


def native_hit_test_code(
    x, y, width, height, titlebar_height=40, border=6,
    maximized=False, on_interactive=False,
):
    """Map a client point to standard Win32 titlebar/resize hit-test codes."""
    if on_interactive or not (0 <= x < width and 0 <= y < height):
        return None

    if not maximized:
        left = x < border
        right = x >= width - border
        top = y < border
        bottom = y >= height - border

        if top and left:
            return 13  # HTTOPLEFT
        if top and right:
            return 14  # HTTOPRIGHT
        if bottom and left:
            return 16  # HTBOTTOMLEFT
        if bottom and right:
            return 17  # HTBOTTOMRIGHT
        if left:
            return 10  # HTLEFT
        if right:
            return 11  # HTRIGHT
        if top:
            return 12  # HTTOP
        if bottom:
            return 15  # HTBOTTOM

    if 0 <= y < titlebar_height and 0 <= x < width:
        return 2  # HTCAPTION
    return None


def _native_windows_window_state(window):
    """Return the real Win32 minimized/maximized/normal state, if available."""
    if os.name != 'nt':
        return None
    try:
        import ctypes

        user32 = getattr(qtwidgets, 'windows_user32', None)
        hwnd = getattr(qtwidgets, 'windows_hwnd', None)
        if user32 is None or hwnd is None:
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            hwnd = ctypes.c_void_p(int(window.winId()))
            user32.IsIconic.argtypes = (ctypes.c_void_p,)
            user32.IsIconic.restype = ctypes.c_int
            user32.IsZoomed.argtypes = (ctypes.c_void_p,)
            user32.IsZoomed.restype = ctypes.c_int
            qtwidgets.windows_user32 = user32
            qtwidgets.windows_hwnd = hwnd

        if user32.IsIconic(hwnd):
            return Qt.WindowState.WindowMinimized
        if user32.IsZoomed(hwnd):
            return Qt.WindowState.WindowMaximized
        return Qt.WindowState.WindowNoState
    except Exception:
        return None

def start_native_window_move(window):
    """Ask the platform window manager to move/restore/snap this window."""
    handle = window.windowHandle()
    return bool(handle is not None and handle.startSystemMove())


def enable_windows_snap(window):
    """Enable the Win32 styles required for Snap on a frameless main window."""
    if os.name != "nt":
        return False

    try:
        import ctypes

        user32 = getattr(qtwidgets, "windows_user32", None)
        if user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.IsIconic.argtypes = (ctypes.c_void_p,)
            user32.IsIconic.restype = ctypes.c_int
            user32.IsZoomed.argtypes = (ctypes.c_void_p,)
            user32.IsZoomed.restype = ctypes.c_int
            qtwidgets.windows_user32 = user32

        get_window_long = (
            getattr(user32, "GetWindowLongPtrW", None)
            or user32.GetWindowLongW
        )
        set_window_long = (
            getattr(user32, "SetWindowLongPtrW", None)
            or user32.SetWindowLongW
        )
        get_window_long.argtypes = (ctypes.c_void_p, ctypes.c_int)
        get_window_long.restype = ctypes.c_ssize_t
        set_window_long.argtypes = (
            ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t
        )
        set_window_long.restype = ctypes.c_ssize_t

        hwnd = ctypes.c_void_p(int(window.winId()))
        qtwidgets.windows_hwnd = hwnd
        gwl_style = -16
        ws_thickframe = 0x00040000
        ws_maximizebox = 0x00010000
        ws_minimizebox = 0x00020000
        ws_sysmenu = 0x00080000
        required_styles = (
            ws_thickframe
            | ws_maximizebox
            | ws_minimizebox
            | ws_sysmenu
        )

        current_style = int(get_window_long(hwnd, gwl_style))
        updated_style = current_style | required_styles
        if updated_style != current_style:
            ctypes.set_last_error(0)
            set_window_long(hwnd, gwl_style, updated_style)
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)

            # Recalculate the frame without moving, resizing, or activating
            # the window. Qt still owns the client area and custom titlebar.
            user32.SetWindowPos.argtypes = (
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            )
            user32.SetWindowPos.restype = ctypes.c_int
            frame_changed = (
                0x0001  # SWP_NOSIZE
                | 0x0002  # SWP_NOMOVE
                | 0x0004  # SWP_NOZORDER
                | 0x0010  # SWP_NOACTIVATE
                | 0x0020  # SWP_FRAMECHANGED
            )
            if not user32.SetWindowPos(
                hwnd, None, 0, 0, 0, 0, frame_changed
            ):
                raise ctypes.WinError(ctypes.get_last_error())

        return True
    except Exception as error:
        print(
            "qtGUI: Warning: Could not enable native Windows snap styles: "
            f"{error}"
        )
        return False


def _window_display_state(window):
    """Prefer Windows' actual placement state so Snap and the button stay in sync."""
    state = window.windowState()
    if state & Qt.WindowState.WindowMinimized:
        saved = getattr(qtwidgets, 'restore_state_after_minimize', None)
        if saved is not None:
            return saved
        return getattr(
            qtwidgets,
            'last_non_minimized_window_state',
            Qt.WindowState.WindowNoState,
        )
    if state & Qt.WindowState.WindowFullScreen:
        return state

    native_state = _native_windows_window_state(window)
    return native_state if native_state is not None else state


def update_maximize_button():
    """Refresh the maximize/restore control from the tracked display state."""
    button = getattr(qtwidgets, 'maximize_button', None)
    if button is None:
        return

    window = getattr(qtwidgets, 'main_window', None)
    if window is not None:
        state = _window_display_state(window)
    else:
        state = getattr(
            qtwidgets,
            'last_non_minimized_window_state',
            Qt.WindowState.WindowNoState,
        )
    is_expanded = bool(
        state & Qt.WindowState.WindowMaximized
        or state & Qt.WindowState.WindowFullScreen
    )
    button.setText('❐' if is_expanded else '□')
    button.setToolTip('Restore' if is_expanded else 'Maximize')


def toggle_window_maximize(window):
    """Toggle using the live state so OS-initiated drag restores stay in sync."""
    state = _window_display_state(window)
    is_expanded = bool(
        state & Qt.WindowState.WindowMaximized
        or state & Qt.WindowState.WindowFullScreen
    )

    if is_expanded:
        qtwidgets.last_non_minimized_window_state = Qt.WindowState.WindowNoState
        qtwidgets.restore_state_after_minimize = None
        window.showNormal()
        normal_geometry = getattr(qtwidgets, 'normal_window_geometry', None)
        if normal_geometry is not None:
            window.setGeometry(*normal_geometry)
    else:
        geometry = window.geometry()
        if (
            geometry.isValid()
            and not (window.windowState() & Qt.WindowState.WindowMinimized)
            and window.windowState() == Qt.WindowState.WindowNoState
        ):
            qtwidgets.normal_window_geometry = (
                geometry.x(),
                geometry.y(),
                geometry.width(),
                geometry.height(),
            )
        qtwidgets.last_non_minimized_window_state = Qt.WindowState.WindowMaximized
        qtwidgets.restore_state_after_minimize = None
        window.showMaximized()

    update_maximize_button()
    QTimer.singleShot(0, update_maximize_button)


def restore_window_display_state(window, state):
    """Restore the state and rectangle remembered before minimization."""
    if state & Qt.WindowState.WindowFullScreen:
        window.showFullScreen()
    elif state & Qt.WindowState.WindowMaximized:
        window.showMaximized()
    else:
        window.showNormal()
        normal_geometry = getattr(qtwidgets, 'normal_window_geometry', None)
        if normal_geometry is not None:
            window.setGeometry(*normal_geometry)

    qtwidgets.last_non_minimized_window_state = state
    qtwidgets.restore_state_after_minimize = None
    update_maximize_button()


def save_window_geometry():
    """Persist geometry only from a visible, normal-state window."""
    window = getattr(qtwidgets, 'main_window', None)
    if window is None:
        return

    state = window.windowState()
    if state != Qt.WindowState.WindowNoState:
        return

    if getattr(
        qtwidgets,
        'last_non_minimized_window_state',
        Qt.WindowState.WindowNoState,
    ) != Qt.WindowState.WindowNoState:
        return

    # Keep a separate restored rectangle. Do not rely on normalGeometry(),
    # which can be stale for frameless windows after a state transition.
    geometry = window.geometry()
    if not geometry.isValid():
        return

    normal_geometry = (
        geometry.x(),
        geometry.y(),
        geometry.width(),
        geometry.height(),
    )
    qtwidgets.normal_window_geometry = normal_geometry
    setting.set('qtGUI.geometry', list(normal_geometry))
    setting.save()


def cleanup_bnk_tool():
    """Stop BNK audio playback and remove its temporary cache on exit."""
    # Stop the autoplay worker without changing the saved user preference.
    setting.set('bnk_tool.auto_play', False)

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
    """Build and run the GUI, invoking on_shown after the main window appears."""
    build_app(on_shown)

# utils
def read_background_rgba(path):
    """Decode the theme image before the main window is shown."""
    from PIL import Image

    with Image.open(path) as source:
        rgba = source.convert('RGBA')
        return rgba.width, rgba.height, rgba.tobytes()


def load_theme_pixmap(path):
    """Build a complete QPixmap synchronously so no black frame is shown."""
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
        'background': f'{theme_dir}/background.webp',
        'titlebaricon': f'{theme_dir}/titlebaricon.png',
        'appicon': app_icon
    }

    # Fixed accent color; no wallpaper or palette-extraction package is required.
    r, g, b = 178, 62, 128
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
        QScrollArea {{
            border: none;
            background-color: transparent;
        }}         
        QToolButton {{
            min-height: 30;
            border-bottom: 2px solid {qtwidgets.accent_color};
        }}
        QToolButton:hover {{ 
            background-color: {qtwidgets.accent_color}; 
        }}
        QToolButton:checked {{ 
            background-color: {qtwidgets.accent_color}; 
        }}
        QCheckBox {{
            min-height: 30;
        }}
        QCheckBox#winLTContextCheckBox:hover {{
            background-color: {qtwidgets.accent_color};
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
        QToolTip {{
            background-color: rgba(0, 0, 0, 127);
            border: none;   
        }}
        QSlider:handle {{
            background-color: {qtwidgets.accent_color};
            border: none;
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


def sync_changelog():
    import requests
    full_changelog_text = ''
    local_file = './pref/changelog.txt'
    try:
        # read online
        url=f'https://api.github.com/repos/BACKSTAB44/LtMAO/commits?sha=nxt&per_page=100'
        response = requests.get(url, timeout=(3, 10))
        response.raise_for_status()
        commits = response.json()
        for commit in commits:
            commit = commit['commit']
            author = commit['author']['name']
            date = commit['author']['date']
            message = commit['message']
            full_changelog_text += f'[{date}] by {author}:\n{message}\n\n'
        with open(local_file, 'w+', encoding='utf-8') as f:
            f.write(full_changelog_text)

    except Exception as e:
        print(f'get_changelog: Error: {e}, switching to local file if exists.')
        if os.path.exists(local_file):
            # read offline
            with open(local_file, 'r', encoding='utf-8') as f:
                full_changelog_text = f.read()
        else:
            full_changelog_text = 'get_changelog: Error: Download changelog failed, no local changelog to read.'
    qtwidgets.changelog_bridge.text_ready.emit(full_changelog_text)
    print('qtGUI: Finish: Sync changelog.')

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
    print('qtGUI: Finish: Build main window.')
    # The log page is created eagerly so logging works from the first frame.
    log.link_main_window(qtwidgets.logbox, qtwidgets.statusbar)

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

def after_window_shown():
    # The remaining pages are imported and built later, one per idle tick.
    control.start_background_prepare()

    # Run the standard startup checks once the main window is visible.
    updater_ui.init(qtwidgets)
    helper.SafeThread.start('check_updates', updater_ui.startup_check)

    def create_launch_shortcut():
        # Avoid importing win32com on normal launches, but migrate shortcuts
        # created by the temporary LtMAO-nxt filename back to LtMAO.
        root_dir = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        launch_file = os.path.join(root_dir, 'LtMAO.lnk')
        needs_migration = os.path.exists(os.path.join(root_dir, 'LtMAO-nxt.lnk'))
        try:
            import userpaths
            desktop_dir = userpaths.get_desktop()
            needs_migration = needs_migration or os.path.exists(
                os.path.join(desktop_dir, 'LtMAO-nxt.lnk')
            )
        except Exception:
            pass

        if os.path.exists(launch_file) and not needs_migration:
            return

        from .. import winLT
        try:
            winLT.Shortcut.update_shortcuts(qtwidgets.theme_paths['appicon'])
            winLT.Shortcut.create_launch(qtwidgets.theme_paths['appicon'])
        except Exception:
            import traceback
            log_file = './pref/shortcut_error.log'
            with open(log_file, 'w', encoding='utf-8') as output:
                output.write(traceback.format_exc())
            raise

    helper.SafeThread.start('create_launch_shortcut', create_launch_shortcut)


# builds
def build_app(on_shown=None):
    # Create the Qt application and schedule imports/layout work after the
    # event loop starts. No splash window or splash image is created.
    qtwidgets.app = app = QApplication([])
    app.aboutToQuit.connect(cleanup_bnk_tool)
    qtwidgets.changelog_text = ''
    qtwidgets.changelog_bridge = ChangelogBridge()
    qtwidgets.version_bridge = VersionBridge()
    setup_application_style(app)
    prepare_theme()

    def create_main_window():
        try:
            before_main_window()

            qtwidgets.main_window = window = LtMAOMainWindow()
            build_main_window(window)
            after_main_window()
            build_initial_page()

            window.show()
            # FramelessWindowHint removes the Win32 resize/maximize styles.
            # Restore the styles Windows needs for drag-to-edge Snap behavior.
            enable_windows_snap(window)
            window.activateWindow()
            after_window_shown()
            if on_shown is not None:
                on_shown()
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

    default_geometry = [428, 214, 1280, 640]
    geometry = setting.get('qtGUI.geometry', default_geometry)

    # Recover a geometry value left behind by older builds that persisted a
    # maximized/fullscreen rectangle as the user's normal window size.
    screen = QApplication.primaryScreen()
    if screen is not None and isinstance(geometry, (list, tuple)) and len(geometry) == 4:
        available = screen.availableGeometry()
        try:
            saved_width = int(geometry[2])
            saved_height = int(geometry[3])
        except (TypeError, ValueError):
            saved_width = saved_height = 0

        if (
            saved_width >= available.width() - 2
            and saved_height >= available.height() - 2
        ):
            geometry = default_geometry
            setting.set('qtGUI.geometry', geometry)
            setting.save()

    window.setGeometry(*geometry)
    window.setWindowIcon(QIcon(qtwidgets.theme_paths['appicon']))
    window.setWindowFlags(Qt.Window|Qt.FramelessWindowHint|Qt.WindowMinMaxButtonsHint)
    #window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) this fuck up f3d for some reason
    window.setContentsMargins(0, 0, 0, 0)
    window.setStyleSheet(qtwidgets.window_stylesheet)
    # Decode and attach the current theme background before showing the
    # window, avoiding an empty background frame.
    background_pixmap = load_theme_pixmap(qtwidgets.theme_paths['background'])
    background_widget = QLabel()
    background_widget.setObjectName('backgroundWidget')
    background_widget.setMinimumSize(0, 0)
    background_widget.setStyleSheet(
        '#backgroundWidget { border: 1px solid black; }'
    )
    background_widget.setPixmap(background_pixmap)
    background_widget.setScaledContents(True)
    layout = QVBoxLayout()
    build_main_layout(background_widget, layout)
    background_widget.setLayout(layout)
    window.setCentralWidget(background_widget)
    # Native Win32 hit-testing handles resize edges without overlay widgets.

    # Qt/Windows can drop the maximized bit while minimizing. Keep the
    # last visible state independently and do not overwrite it during restore.
    qtwidgets.last_non_minimized_window_state = Qt.WindowState.WindowNoState
    qtwidgets.restore_state_after_minimize = None
    initial_geometry = window.geometry()
    qtwidgets.normal_window_geometry = (
        initial_geometry.x(),
        initial_geometry.y(),
        initial_geometry.width(),
        initial_geometry.height(),
    )
    qtwidgets.window_geometry_save_timer = QTimer(window)
    qtwidgets.window_geometry_save_timer.setSingleShot(True)
    qtwidgets.window_geometry_save_timer.setInterval(250)
    qtwidgets.window_geometry_save_timer.timeout.connect(save_window_geometry)

    # events
    def changeEvent(event):
        if event.type() == QEvent.Type.WindowStateChange:
            old_state = event.oldState()
            new_state = window.windowState()
            was_minimized = bool(old_state & Qt.WindowState.WindowMinimized)
            is_minimized = bool(new_state & Qt.WindowState.WindowMinimized)
            restoring_from_minimize = was_minimized and not is_minimized

            if is_minimized and not was_minimized:
                previous_state = qtwidgets.last_non_minimized_window_state
                if old_state & Qt.WindowState.WindowFullScreen:
                    previous_state = Qt.WindowState.WindowFullScreen
                elif old_state & Qt.WindowState.WindowMaximized:
                    previous_state = Qt.WindowState.WindowMaximized
                qtwidgets.restore_state_after_minimize = previous_state

                if (
                    setting.get('qtGUI.minimize_to_tray', False)
                    and QSystemTrayIcon.isSystemTrayAvailable()
                ):
                    tray_icon = getattr(qtwidgets, 'tray_icon', None)
                    if tray_icon is not None:
                        tray_icon.show()
                        QTimer.singleShot(0, window.hide)

            elif restoring_from_minimize:
                # Keep the saved display state authoritative until the queued
                # restore call has actually been applied. Do not replace it
                # with the temporary WindowNoState reported by Windows.
                previous_state = qtwidgets.restore_state_after_minimize
                if previous_state is None:
                    previous_state = qtwidgets.last_non_minimized_window_state
                qtwidgets.last_non_minimized_window_state = previous_state
                QTimer.singleShot(
                    0,
                    lambda state=previous_state: restore_window_display_state(
                        window, state
                    ),
                )

            elif not is_minimized:
                if new_state & Qt.WindowState.WindowFullScreen:
                    qtwidgets.last_non_minimized_window_state = (
                        Qt.WindowState.WindowFullScreen
                    )
                elif new_state & Qt.WindowState.WindowMaximized:
                    qtwidgets.last_non_minimized_window_state = (
                        Qt.WindowState.WindowMaximized
                    )
                else:
                    qtwidgets.last_non_minimized_window_state = (
                        Qt.WindowState.WindowNoState
                    )
                    # Native drag-to-restore can transition a frameless
                    # maximized window back to normal without our titlebar
                    # receiving the initiating mouse events.
                    QTimer.singleShot(0, save_window_geometry)

            update_maximize_button()
            QTimer.singleShot(0, window.sync_native_window_state)
        event.accept()
    window.window_state_change_handler = changeEvent
    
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
    
    print('qtGUI: Finish: Build main window.')

def build_grips(window: QMainWindow):
    grip_size = 6

    def build_edge_grip(name, edges, cursor):
        edge_grip = QWidget(window)
        edge_grip.setObjectName(f'resizeGrip{name}')
        edge_grip.setStyleSheet('background-color: transparent')
        edge_grip.setCursor(cursor)
        edge_grip.resize_start_pos = None
        edge_grip.resize_start_geometry = None

        def mousePressEvent(event):
            if event.button() == Qt.MouseButton.LeftButton:
                edge_grip.resize_start_pos = event.globalPosition().toPoint()
                edge_grip.resize_start_geometry = window.geometry()
            event.accept()

        def mouseMoveEvent(event):
            if (
                edge_grip.resize_start_pos is not None
                and event.buttons() & Qt.MouseButton.LeftButton
            ):
                delta = event.globalPosition().toPoint() - edge_grip.resize_start_pos
                start = edge_grip.resize_start_geometry

                x = start.x()
                y = start.y()
                width = start.width()
                height = start.height()

                if edges & Qt.Edge.LeftEdge:
                    width = max(window.minimumWidth(), start.width() - delta.x())
                    x = start.x() + start.width() - width
                elif edges & Qt.Edge.RightEdge:
                    width = max(window.minimumWidth(), start.width() + delta.x())

                if edges & Qt.Edge.TopEdge:
                    height = max(window.minimumHeight(), start.height() - delta.y())
                    y = start.y() + start.height() - height
                elif edges & Qt.Edge.BottomEdge:
                    height = max(window.minimumHeight(), start.height() + delta.y())

                window.setGeometry(x, y, width, height)
            event.accept()

        def mouseReleaseEvent(event):
            edge_grip.resize_start_pos = None
            edge_grip.resize_start_geometry = None
            save_window_geometry()
            event.accept()

        edge_grip.mousePressEvent = mousePressEvent
        edge_grip.mouseMoveEvent = mouseMoveEvent
        edge_grip.mouseReleaseEvent = mouseReleaseEvent
        return edge_grip

    horizontal = Qt.CursorShape.SizeHorCursor
    vertical = Qt.CursorShape.SizeVerCursor
    forward_diagonal = Qt.CursorShape.SizeFDiagCursor
    backward_diagonal = Qt.CursorShape.SizeBDiagCursor

    grips = {
        'top': build_edge_grip('Top', Qt.Edge.TopEdge, vertical),
        'bottom': build_edge_grip('Bottom', Qt.Edge.BottomEdge, vertical),
        'left': build_edge_grip('Left', Qt.Edge.LeftEdge, horizontal),
        'right': build_edge_grip('Right', Qt.Edge.RightEdge, horizontal),
        'top_left': build_edge_grip(
            'TopLeft', Qt.Edge.TopEdge | Qt.Edge.LeftEdge, forward_diagonal
        ),
        'top_right': build_edge_grip(
            'TopRight', Qt.Edge.TopEdge | Qt.Edge.RightEdge, backward_diagonal
        ),
        'bottom_left': build_edge_grip(
            'BottomLeft', Qt.Edge.BottomEdge | Qt.Edge.LeftEdge, backward_diagonal
        ),
        'bottom_right': build_edge_grip(
            'BottomRight', Qt.Edge.BottomEdge | Qt.Edge.RightEdge, forward_diagonal
        ),
    }

    def position_grips():
        width = window.width()
        height = window.height()
        edge_length = max(0, width - 2 * grip_size)
        edge_height = max(0, height - 2 * grip_size)

        grips['top'].setGeometry(grip_size, 0, edge_length, grip_size)
        grips['bottom'].setGeometry(
            grip_size, height - grip_size, edge_length, grip_size
        )
        grips['left'].setGeometry(0, grip_size, grip_size, edge_height)
        grips['right'].setGeometry(
            width - grip_size, grip_size, grip_size, edge_height
        )

        grips['top_left'].setGeometry(0, 0, grip_size, grip_size)
        grips['top_right'].setGeometry(
            width - grip_size, 0, grip_size, grip_size
        )
        grips['bottom_left'].setGeometry(
            0, height - grip_size, grip_size, grip_size
        )
        grips['bottom_right'].setGeometry(
            width - grip_size, height - grip_size, grip_size, grip_size
        )

        # Raise grips after the central widget and title bar have been laid out.
        for grip in grips.values():
            grip.raise_()

    def resizeEvent(event):
        position_grips()
        event.accept()

    window.resizeEvent = resizeEvent
    # Position the grips immediately, including before the first show event.
    position_grips()

    print('qtGUI: Finish: Build scale grips.')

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
    
    print('qtGUI: Finish: Build main layout.')

def build_title_bar(widget: QWidget, layout: QBoxLayout):
    widget.setFixedHeight(40)
    qtwidgets.title_bar_widget = widget
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    # icon
    pixmap = QPixmap(qtwidgets.theme_paths['titlebaricon']).scaled(118, 40, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    qtwidgets.icon_label = icon_label = QLabel(pixmap=pixmap)
    icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    layout.addWidget(icon_label, stretch=3)

    # Transparent title labels leave blank titlebar space available to
    # Windows' native WM_NCHITTEST handler for caption dragging and Snap.
    version = qtwidgets.local_version
    title = f' LtMAO-nxt V{version}' if version else ' LtMAO-nxt'
    qtwidgets.title_label = title_label = QLabel(title)
    title_label.setStyleSheet('background-color: rgba(0, 0, 0, 127)')
    title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    layout.addWidget(title_label, stretch=100)

    # buttons
    # update hashes
    update_hashes_button = QToolButton()
    update_hashes_button.setText('🟡 Update Hashes')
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

    def show_tray_cmd(reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            tray_icon.hide()
            restore_state = qtwidgets.restore_state_after_minimize
            if restore_state is None:
                restore_state = qtwidgets.last_non_minimized_window_state
            restore_window_display_state(qtwidgets.main_window, restore_state)
            qtwidgets.main_window.activateWindow()

    tray_icon.activated.connect(show_tray_cmd)

    # minimize
    min_button = QToolButton()
    min_button.setText('−')
    min_button.setToolTip('Minimize')
    min_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    def min_button_cmd(event=False):
        # The window-state handler handles tray routing for this button and
        # taskbar/system-menu minimization alike.
        qtwidgets.main_window.showMinimized()

    min_button.clicked.connect(min_button_cmd)
    layout.addWidget(min_button)

    # maximize / restore
    qtwidgets.maximize_button = max_button = QToolButton()
    max_button.setText('□')
    max_button.setToolTip('Maximize')
    max_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def toggle_maximize(event=False):
        toggle_window_maximize(qtwidgets.main_window)

    max_button.clicked.connect(toggle_maximize)
    layout.addWidget(max_button)

    # close
    close_button = QToolButton()
    close_button.setText('×')
    close_button.setToolTip('Close')
    close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    close_button.clicked.connect(qtwidgets.app.quit)
    layout.addWidget(close_button)

    # Keep the window controls compact while retaining full-height hover areas.
    for titlebar_button in (
        min_button,
        max_button,
        close_button,
    ):
        titlebar_button.setFixedSize(46, widget.height())
        button_font = titlebar_button.font()
        button_font.setPointSize(14)
        titlebar_button.setFont(button_font)
        titlebar_button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )

    update_hashes_button.setFixedHeight(widget.height())
    update_hashes_button.setSizePolicy(
        QSizePolicy.Policy.Preferred,
        QSizePolicy.Policy.Fixed,
    )

    qtwidgets.titlebar_interactive_widgets = (
        update_hashes_button,
        min_button,
        max_button,
        close_button,
    )

    # On Windows, nativeEvent returns HTCAPTION/HT* from WM_NCHITTEST. This
    # lets Windows itself perform drag-to-restore, Snap, resize, and titlebar
    # double-click behavior. Keep the Qt fallback for other window managers.
    if os.name != 'nt':
        def mousePressEvent(event):
            if event.button() == Qt.MouseButton.LeftButton:
                widget.initial_pos = None
                if not start_native_window_move(widget.window()):
                    widget.initial_pos = event.position().toPoint()
            event.accept()
        widget.mousePressEvent = mousePressEvent

        def mouseMoveEvent(event):
            if (
                widget.initial_pos is not None
                and event.buttons() & Qt.MouseButton.LeftButton
            ):
                delta = event.position().toPoint() - widget.initial_pos
                widget.window().move(
                    widget.window().x() + delta.x(),
                    widget.window().y() + delta.y(),
                )
            event.accept()
        widget.mouseMoveEvent = mouseMoveEvent

        def mouseReleaseEvent(event):
            widget.initial_pos = None
            save_window_geometry()
            event.accept()
        widget.mouseReleaseEvent = mouseReleaseEvent

        def mouseDoubleClickEvent(event):
            toggle_window_maximize(qtwidgets.main_window)
            event.accept()
        widget.mouseDoubleClickEvent = mouseDoubleClickEvent

    print('qtGUI: Finish: Build title bar.')
    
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

    print('qtGUI: Finish: Build mid content.')
    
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

    print('qtGUI: Finish: Build status bar.')