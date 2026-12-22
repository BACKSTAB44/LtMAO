"""Minimize / maximize / tray behaviour of the frameless main window.

Everything that can minimize the window (the title-bar button, the taskbar,
Win+D...) ends up in `on_state_change`, so they all behave the same way.

Qt delivers window-state events asynchronously. The old code called
`showNormal()` and then `showMinimized()` from the button; the late "now normal"
event then re-maximized the window and cancelled the minimize. The window is now
minimized directly and its maximized state is remembered from the events.
"""
from PySide6.QtCore import Qt, QTimer


class WindowStateController:
    def __init__(self, window, tray_icon, tray_enabled):
        self.window = window
        self.tray_icon = tray_icon
        self.tray_enabled = tray_enabled    # callable -> bool
        self.restore_maximized = False      # window was maximized when it left the screen
        self.in_tray = False

    # ------------------------------------------------------------ helpers
    def _use_tray(self):
        return bool(self.tray_enabled()) and self.tray_icon.isSystemTrayAvailable()

    def _is_maximized_state(self, state):
        return bool(state & Qt.WindowState.WindowMaximized)

    # ------------------------------------------------------------- events
    def on_state_change(self, old_state):
        """Call from the window's WindowStateChange event."""
        state = self.window.windowState()
        minimized = bool(state & Qt.WindowState.WindowMinimized)
        was_minimized = bool(old_state & Qt.WindowState.WindowMinimized)

        if minimized and not was_minimized:
            if self._is_maximized_state(old_state) or self._is_maximized_state(state):
                self.restore_maximized = True
            if self._use_tray():
                # Taskbar and button minimize both end up here. Deferred so the
                # native minimize finishes before the window is hidden.
                QTimer.singleShot(0, self.hide_to_tray)
        elif not minimized and was_minimized and not self.in_tray:
            # Restored from the taskbar: make sure a maximized window comes back
            # maximized (the frameless window may not do it by itself).
            if self.restore_maximized and not self.window.isMaximized():
                QTimer.singleShot(0, self.window.showMaximized)
            self.restore_maximized = False

    # ----------------------------------------------------------- commands
    def minimize(self):
        """Title-bar minimize button."""
        if self._use_tray():
            self.hide_to_tray()
            return
        if self.window.isMaximized():
            self.restore_maximized = True
        self.window.showMinimized()

    def hide_to_tray(self):
        if self.in_tray or not self._use_tray():
            return
        if self.window.isMaximized():
            self.restore_maximized = True
        self.in_tray = True
        self.tray_icon.show()
        self.window.hide()

    def restore_from_tray(self):
        self.tray_icon.hide()
        was_maximized = self.restore_maximized
        self.restore_maximized = False
        self.in_tray = False
        # showNormal/showMaximized also clear the minimized flag that a window
        # hidden from the taskbar still carries.
        if was_maximized:
            self.window.showMaximized()
        else:
            self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()
