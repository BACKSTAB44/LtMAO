"""A main window that behaves like a regular Windows window.

LtMAO draws its own title bar, but moving, resizing, snapping, maximizing and
restoring are all left to Windows. The window keeps the normal window styles,
removes the visible frame (WM_NCCALCSIZE) and tells Windows which part of the
window is the title bar and which parts are resize borders (WM_NCHITTEST).

Size, position and the maximized state are saved while the program runs and
restored on the next launch.
"""
import ctypes
import os

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMainWindow, QSystemTrayIcon

from .. import setting

IS_WINDOWS = os.name == 'nt'

STATE_KEY = 'qtGUI.window'
DEFAULT_SIZE = (1280, 640)
# Pages shrink with the window down to this size (the background picture's).
MINIMUM_SIZE = (960, 540)
RESIZE_BORDER = 6                          # logical pixels
SAVE_DELAY_MS = 300

_TITLEBAR_ICON_CACHE = {}


def titlebar_icon(name):
    """Return a crisp, subtly dimensional icon for a custom title-bar control."""
    cached = _TITLEBAR_ICON_CACHE.get(name)
    if cached is not None:
        return cached

    path = QPainterPath()
    if name == 'minimize':
        path.moveTo(4.0, 11.0)
        path.lineTo(14.0, 11.0)
    elif name == 'maximize':
        path.addRect(4.5, 3.75, 9.0, 9.0)
    elif name == 'restore':
        # Draw the rear window as an open corner so the front window stays clear.
        path.moveTo(6.5, 3.5)
        path.lineTo(14.0, 3.5)
        path.lineTo(14.0, 11.0)

        front = QPainterPath()
        front.moveTo(4.0, 6.5)
        front.lineTo(11.5, 6.5)
        front.lineTo(11.5, 14.0)
        front.lineTo(4.0, 14.0)
        front.closeSubpath()
        path.addPath(front)
    elif name == 'close':
        path.moveTo(5.0, 5.0)
        path.lineTo(13.0, 13.0)
        path.moveTo(13.0, 5.0)
        path.lineTo(5.0, 13.0)
    else:
        raise ValueError(f'Unknown title-bar icon: {name}')

    # Render at 3x device resolution so the 18 px icon remains clean on
    # standard and high-DPI displays. The shadow and highlight add definition
    # without making the strokes look heavy.
    scale = 3
    pixmap = QPixmap(18 * scale, 18 * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    painter.save()
    painter.translate(0.7, 0.9)
    shadow_pen = QPen(
        QColor(0, 0, 0, 175),
        2.8,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(shadow_pen)
    painter.drawPath(path)
    painter.restore()

    gradient = QLinearGradient(4.0, 3.0, 14.0, 14.0)
    gradient.setColorAt(0.0, QColor(255, 255, 255, 250))
    gradient.setColorAt(0.55, QColor(226, 226, 226, 250))
    gradient.setColorAt(1.0, QColor(178, 178, 178, 250))

    painter.save()
    main_pen = QPen(
        QBrush(gradient),
        1.8,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(main_pen)
    painter.drawPath(path)

    painter.translate(-0.2, -0.25)
    highlight_pen = QPen(
        QColor(255, 255, 255, 95),
        0.6,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(highlight_pen)
    painter.drawPath(path)
    painter.restore()

    painter.end()
    icon = QIcon(pixmap)
    _TITLEBAR_ICON_CACHE[name] = icon
    return icon

if IS_WINDOWS:
    from ctypes import wintypes

    GWL_STYLE = -16
    WS_CAPTION = 0x00C00000
    WS_SYSMENU = 0x00080000
    WS_THICKFRAME = 0x00040000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000

    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020

    WM_NCCALCSIZE = 0x0083
    WM_NCHITTEST = 0x0084
    WM_SYSCOMMAND = 0x0112

    SC_MINIMIZE = 0xF020
    SC_MAXIMIZE = 0xF030
    SC_RESTORE = 0xF120

    SW_HIDE = 0
    SW_SHOWNORMAL = 1
    SW_RESTORE = 9
    MONITOR_DEFAULTTONEAREST = 2
    ABM_GETAUTOHIDEBAREX = 0x000B

    HTCLIENT = 1
    HTCAPTION = 2
    HTLEFT = 10
    HTRIGHT = 11
    HTTOP = 12
    HTTOPLEFT = 13
    HTTOPRIGHT = 14
    HTBOTTOM = 15
    HTBOTTOMLEFT = 16
    HTBOTTOMRIGHT = 17

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('rcMonitor', wintypes.RECT),
            ('rcWork', wintypes.RECT),
            ('dwFlags', wintypes.DWORD),
        ]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ('length', wintypes.UINT),
            ('flags', wintypes.UINT),
            ('showCmd', wintypes.UINT),
            ('ptMinPosition', wintypes.POINT),
            ('ptMaxPosition', wintypes.POINT),
            ('rcNormalPosition', wintypes.RECT),
        ]

    class APPBARDATA(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('hWnd', wintypes.HWND),
            ('uCallbackMessage', wintypes.UINT),
            ('uEdge', wintypes.UINT),
            ('rc', wintypes.RECT),
            ('lParam', wintypes.LPARAM),
        ]

    # Private DLL handles, so these prototypes do not affect other modules.
    user32 = ctypes.WinDLL('user32')
    shell32 = ctypes.WinDLL('shell32')

    def _declare(function, restype, *argtypes):
        function.restype = restype
        function.argtypes = argtypes

    _declare(user32.GetWindowLongPtrW, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int)
    _declare(user32.SetWindowLongPtrW, ctypes.c_ssize_t,
             wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    _declare(user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND,
             ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _declare(user32.IsZoomed, wintypes.BOOL, wintypes.HWND)
    _declare(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
    _declare(user32.IsWindowVisible, wintypes.BOOL, wintypes.HWND)
    _declare(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _declare(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
    _declare(user32.PostMessageW, wintypes.BOOL,
             wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _declare(user32.ScreenToClient, wintypes.BOOL,
             wintypes.HWND, ctypes.POINTER(wintypes.POINT))
    _declare(user32.GetClientRect, wintypes.BOOL,
             wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _declare(user32.GetWindowRect, wintypes.BOOL,
             wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _declare(user32.GetWindowPlacement, wintypes.BOOL,
             wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT))
    _declare(user32.SetWindowPlacement, wintypes.BOOL,
             wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT))
    _declare(user32.MonitorFromRect, wintypes.HANDLE,
             ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
    _declare(user32.GetMonitorInfoW, wintypes.BOOL,
             wintypes.HANDLE, ctypes.POINTER(MONITORINFO))
    _declare(shell32.SHAppBarMessage, ctypes.c_size_t,
             wintypes.DWORD, ctypes.POINTER(APPBARDATA))

    def _monitor_info(rect):
        """Monitor and work area of the screen nearest to `rect`."""
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        monitor = user32.MonitorFromRect(ctypes.byref(rect), MONITOR_DEFAULTTONEAREST)
        user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        return info

    def _fit_maximized_client(rect):
        """Trim a maximized window's client area to the visible work area.

        Windows makes a maximized window slightly larger than the screen to
        hide its resize borders. Without this, the outer pixels of the title bar
        buttons would be off-screen.
        """
        info = _monitor_info(rect)
        work, monitor = info.rcWork, info.rcMonitor
        rect.left = max(rect.left, work.left)
        rect.top = max(rect.top, work.top)
        rect.right = min(rect.right, work.right)
        rect.bottom = min(rect.bottom, work.bottom)

        # Leave a sliver free so an auto-hidden taskbar can still be summoned.
        for edge, side, step in (
            (0, 'left', 2), (1, 'top', 2), (2, 'right', -2), (3, 'bottom', -2),
        ):
            if getattr(rect, side) != getattr(monitor, side):
                continue
            data = APPBARDATA()
            data.cbSize = ctypes.sizeof(data)
            data.uEdge = edge
            data.rc = monitor
            if shell32.SHAppBarMessage(ABM_GETAUTOHIDEBAREX, ctypes.byref(data)):
                setattr(rect, side, getattr(rect, side) + step)


def _minimum_size(screen):
    """Keep the configured minimum height and fit the width to the screen."""
    width, height = MINIMUM_SIZE
    if screen is None:
        return width, height
    area = screen.availableGeometry()
    # Keep the HAI minimum height. Only the width is reduced for narrow
    # displays; allowing the height to fall below this value makes NXT
    # resizable much shorter than the legacy window.
    return min(width, area.width() // 2), height


def _valid_state(state):
    try:
        left, top, right, bottom = (int(value) for value in state['rect'])
    except (KeyError, TypeError, ValueError):
        return False
    return right - left > 0 and bottom - top > 0


class StandardWindow(QMainWindow):
    """QMainWindow with a custom title bar and native window behaviour."""

    def __init__(self):
        super().__init__()
        self._hwnd = None
        self._drag_widgets = ()
        self._maximize_button = None
        self._tray_icon = None
        self._restoring_state = True
        self._state_dirty = False

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save_state)

        if IS_WINDOWS:
            self.setWindowFlags(
                Qt.WindowType.Window
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowMinMaxButtonsHint
            )
        # The smallest screen's limit until the window knows where it is, so
        # that restoring a saved position is never enlarged.
        sizes = [_minimum_size(screen) for screen in QApplication.screens()]
        self.setMinimumSize(*(min(sizes) if sizes else MINIMUM_SIZE))

    # ------------------------------------------------------------ title bar

    def set_title_bar(self, drag_widgets, maximize_button, tray_icon):
        """`drag_widgets` are the parts of the title bar that move the window."""
        self._drag_widgets = tuple(drag_widgets)
        self._maximize_button = maximize_button
        self._tray_icon = tray_icon
        self._update_maximize_button()

    def minimize(self):
        if not self._system_command('SC_MINIMIZE'):
            self.showMinimized()

    def toggle_maximize(self):
        maximized = self.isMaximized()
        command = 'SC_RESTORE' if maximized else 'SC_MAXIMIZE'
        if not self._system_command(command):
            self.showNormal() if maximized else self.showMaximized()

    def _system_command(self, name):
        """Do what the native title bar buttons do, animations included."""
        if not IS_WINDOWS or self._hwnd is None:
            return False
        user32.PostMessageW(self._hwnd, WM_SYSCOMMAND, globals()[name], 0)
        return True

    def _update_maximize_button(self):
        if self._maximize_button is None:
            return
        maximized = self.isMaximized()
        self._maximize_button.setIcon(
            titlebar_icon('restore' if maximized else 'maximize')
        )
        self._maximize_button.setText('')

    # ---------------------------------------------------------- system tray

    def _hide_to_tray(self):
        if not self.isMinimized():
            return
        self._tray_icon.show()
        # Hide and restore through Windows itself, so that it keeps the
        # window's position and maximized or snapped state. Qt's hide()/show()
        # would apply Qt's own geometry instead.
        if IS_WINDOWS and self._hwnd is not None:
            user32.ShowWindow(self._hwnd, SW_HIDE)
        else:
            self.hide()

    def restore_from_tray(self):
        self._tray_icon.hide()
        if IS_WINDOWS and self._hwnd is not None:
            user32.ShowWindow(self._hwnd, SW_RESTORE)
            user32.SetForegroundWindow(self._hwnd)
        else:
            self.showNormal()
        self.activateWindow()

    # ----------------------------------------------------- saved state

    def show_restored(self):
        """Show the window the way it was when LtMAO was last closed."""
        # Geometry events raised while applying the saved state are not user
        # changes and must not write stale values back into settings.json.
        self._restoring_state = True
        self._state_dirty = False
        self._save_timer.stop()

        state = setting.get(STATE_KEY, None)
        maximized = isinstance(state, dict) and bool(state.get('maximized'))

        rect = state['rect'] if IS_WINDOWS and _valid_state(state) else None

        # An explicit size also stops show() from resizing to the size hint.
        self.setGeometry(*self._initial_geometry())

        if IS_WINDOWS:
            self._apply_native_style()
        if rect is not None:
            # Twice: moving to a monitor with another scale factor makes Qt
            # rescale the window after the first call.
            self._set_placement(rect)
            self._set_placement(rect)
            # show() applies Qt's own geometry, so it has to match.
            self.setGeometry(self.windowHandle().geometry())

        if maximized:
            self.showMaximized()
        else:
            self.show()
            if rect is not None:
                # Undo any rounding from Qt's scaled coordinates.
                self._set_placement(rect, SW_SHOWNORMAL)
        self._update_maximize_button()

        self.windowHandle().screenChanged.connect(self._update_minimum_size)
        self._update_minimum_size(self.screen())
        QTimer.singleShot(0, self._finish_state_restore)

    def _finish_state_restore(self):
        self._restoring_state = False

    def _update_minimum_size(self, screen):
        self.setMinimumSize(*_minimum_size(screen))

    def _initial_geometry(self):
        """First-run geometry, kept inside the primary screen."""
        x = y = None
        width, height = DEFAULT_SIZE

        screen = QApplication.primaryScreen()
        if screen is None:
            return (x or 0, y or 0, width, height)

        area = screen.availableGeometry()
        minimum_width, minimum_height = _minimum_size(screen)
        width = max(minimum_width, min(width, area.width()))
        height = max(minimum_height, min(height, area.height()))
        fits = (
            x is not None
            and area.left() <= x <= area.right() - width + 1
            and area.top() <= y <= area.bottom() - height + 1
        )
        if not fits:
            x = area.left() + max(0, (area.width() - width) // 2)
            y = area.top() + max(0, (area.height() - height) // 2)
        return (x, y, width, height)

    def _placement(self):
        if not IS_WINDOWS or self._hwnd is None:
            return None
        placement = WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(placement)
        if not user32.GetWindowPlacement(self._hwnd, ctypes.byref(placement)):
            return None
        return placement

    def _set_placement(self, rect, show_command=None):
        placement = self._placement()
        if placement is None:
            return
        placement.flags = 0
        placement.showCmd = SW_HIDE if show_command is None else show_command
        placement.rcNormalPosition = wintypes.RECT(*(int(value) for value in rect))
        # Windows moves the rectangle back on screen if its monitor is gone.
        user32.SetWindowPlacement(self._hwnd, ctypes.byref(placement))

    def _capture_state(self):
        """Current state, or None while there is nothing worth remembering."""
        if not IS_WINDOWS or self._hwnd is None:
            return None
        # A minimized or tray-hidden window keeps the previously saved state.
        if (
            user32.IsIconic(self._hwnd)
            or not user32.IsWindowVisible(self._hwnd)
        ):
            return None
        placement = self._placement()
        window = wintypes.RECT()
        if placement is None or not user32.GetWindowRect(
            self._hwnd, ctypes.byref(window)
        ):
            return None

        info = _monitor_info(window)
        # Window placements use "workspace" coordinates, offset by a taskbar
        # that sits at the top or left of the screen.
        offset_x = info.rcWork.left - info.rcMonitor.left
        offset_y = info.rcWork.top - info.rcMonitor.top
        maximized = bool(user32.IsZoomed(self._hwnd))

        if not maximized:
            # The real rectangle, so a snapped window reopens where it was.
            rect = [
                window.left - offset_x, window.top - offset_y,
                window.right - offset_x, window.bottom - offset_y,
            ]
        else:
            normal = placement.rcNormalPosition
            rect = [normal.left, normal.top, normal.right, normal.bottom]
            # Reopen maximized on the same monitor.
            center_x = (rect[0] + rect[2]) // 2 + offset_x
            center_y = (rect[1] + rect[3]) // 2 + offset_y
            monitor = info.rcMonitor
            if not (
                monitor.left <= center_x < monitor.right
                and monitor.top <= center_y < monitor.bottom
            ):
                width, height = rect[2] - rect[0], rect[3] - rect[1]
                left = info.rcWork.left - offset_x
                top = info.rcWork.top - offset_y
                rect = [left, top, left + width, top + height]

        return {'rect': rect, 'maximized': maximized}

    def save_state(self):
        if self._restoring_state or not self._state_dirty:
            return
        state = self._capture_state()
        if state is None:
            return
        if state != setting.get(STATE_KEY, None):
            setting.set(STATE_KEY, state)
            setting.save()
        self._state_dirty = False

    # --------------------------------------------------------------- events

    def moveEvent(self, event):
        super().moveEvent(event)
        if not self._restoring_state:
            self._state_dirty = True
            self._save_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._restoring_state:
            self._state_dirty = True
            self._save_timer.start()

    def closeEvent(self, event):
        self.save_state()
        setting.save_if_needed()
        super().closeEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QEvent.Type.WindowStateChange:
            return
        self._update_maximize_button()
        if not self._restoring_state:
            self._state_dirty = True
            self._save_timer.start()

        minimized_now = self.isMinimized() and not (
            event.oldState() & Qt.WindowState.WindowMinimized
        )
        if (
            minimized_now
            and self._tray_icon is not None
            and setting.get('qtGUI.minimize_to_tray', False)
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            QTimer.singleShot(0, self._hide_to_tray)

    def event(self, event):
        handled = super().event(event)
        # Qt can recreate the native window; give the new one the same styles.
        if (
            IS_WINDOWS
            and event.type() == QEvent.Type.WinIdChange
            and self._hwnd is not None
        ):
            QTimer.singleShot(0, self._apply_native_style)
        return handled

    # ------------------------------------------------------- native window

    def _apply_native_style(self):
        self._hwnd = int(self.winId())
        style = user32.GetWindowLongPtrW(self._hwnd, GWL_STYLE)
        user32.SetWindowLongPtrW(
            self._hwnd,
            GWL_STYLE,
            style | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME
            | WS_MINIMIZEBOX | WS_MAXIMIZEBOX,
        )
        user32.SetWindowPos(
            self._hwnd, None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
            | SWP_FRAMECHANGED,
        )

    def nativeEvent(self, event_type, message):
        if IS_WINDOWS and self._hwnd is not None and event_type == b'windows_generic_MSG':
            msg = wintypes.MSG.from_address(int(message))
            if msg.hWnd == self._hwnd:
                if msg.message == WM_NCCALCSIZE:
                    # The client area is the whole window: no visible frame.
                    if user32.IsZoomed(self._hwnd):
                        _fit_maximized_client(
                            wintypes.RECT.from_address(msg.lParam)
                        )
                    return True, 0
                if msg.message == WM_NCHITTEST:
                    return True, self._hit_test(msg.lParam)
        return False, 0

    def _hit_test(self, lparam):
        """Tell Windows what is under the mouse."""
        point = wintypes.POINT(
            ctypes.c_short(lparam & 0xFFFF).value,
            ctypes.c_short((lparam >> 16) & 0xFFFF).value,
        )
        user32.ScreenToClient(self._hwnd, ctypes.byref(point))
        scale = self.devicePixelRatioF()

        # A maximized window cannot be resized by its edges.
        if not user32.IsZoomed(self._hwnd):
            client = wintypes.RECT()
            user32.GetClientRect(self._hwnd, ctypes.byref(client))
            border = max(1, round(RESIZE_BORDER * scale))
            left = point.x < border
            right = point.x >= client.right - border
            top = point.y < border
            bottom = point.y >= client.bottom - border
            if top:
                return HTTOPLEFT if left else HTTOPRIGHT if right else HTTOP
            if bottom:
                return HTBOTTOMLEFT if left else HTBOTTOMRIGHT if right else HTBOTTOM
            if left:
                return HTLEFT
            if right:
                return HTRIGHT

        child = self.childAt(QPoint(int(point.x / scale), int(point.y / scale)))
        return HTCAPTION if child in self._drag_widgets else HTCLIENT
