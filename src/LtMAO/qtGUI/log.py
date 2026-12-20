from PySide6.QtCore import (
    Signal,
    QObject,
    QTimer
)
import sys
import threading
from collections import deque
from datetime import datetime

# Lines are coalesced and flushed to the widgets on a timer. Emitting one Qt
# signal (and one widget update) per print() froze the UI for seconds when an
# operation printed thousands of lines.
FLUSH_INTERVAL_MS = 50
# The log box keeps 1000 blocks anyway, so never render more than that at once.
MAX_LINES_PER_FLUSH = 1000

class Log(QObject):
    logbox_signal = Signal(str)
    statusbar_signal = Signal(str)

    def __init__(self, logbox, statusbar):
        QObject.__init__(self)
        self.logbox = logbox
        self.statusbar = statusbar
        self.logbox_signal.connect(logbox.appendPlainText)
        self.statusbar_signal.connect(statusbar.showMessage)
        self._pending = deque()  # deque.append/popleft are thread-safe
        self._timer = QTimer(self)
        self._timer.setInterval(FLUSH_INTERVAL_MS)
        self._timer.timeout.connect(self.flush)
        self._timer.start()

    def write_log(self, msg):
        # Safe to call from any thread: only queues the line.
        self._pending.append(f'[{datetime.now().time()}] {msg}')

    def flush(self):
        pending = self._pending
        if not pending:
            return
        lines = []
        while pending:
            lines.append(pending.popleft())
        lines = lines[-MAX_LINES_PER_FLUSH:]
        self.show_statusbar('🗒️ ' + lines[-1])
        self.write_logbox('\n'.join(lines))
        scrollbar = self.logbox.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
    
    def write_logbox(self, msg):
        self.logbox_signal.emit(msg)

    def show_statusbar(self, msg):
        self.statusbar_signal.emit(msg)

def link_main_window(logbox, statusbar):
    log = Log(logbox, statusbar)
    
    class Writer():
        def write(self, msg):
            msg = msg.strip().replace('\\', '/')
            if msg != '':
                log.write_log(msg)

        def flush(self):
            pass

    writer = Writer()
    sys.stdout = writer
    sys.stderr = writer

    # Hash sync starts before Qt, so replay its in-memory startup messages now
    # that stdout is connected to the GUI log. No startup log file is needed.
    hash_helper = sys.modules.get('LtMAO.hash_helper')
    # sys.modules is populated before a module finishes importing. The hash
    # worker can still be defining hash_helper while the GUI reaches this point.
    flush_startup_log = getattr(hash_helper, 'flush_startup_log', None)
    if callable(flush_startup_log):
        flush_startup_log()

def link_splash(label):
    class SplashLogBridge(QObject):
        message_signal = Signal(str)

        def __init__(self, target):
            super().__init__()
            self.message_signal.connect(target.setText)

    bridge = SplashLogBridge(label)

    class Writer():
        def write(self, msg):
            msg = msg.strip().replace('\\', '/')
            if msg != '':
                # Emit from worker threads; Qt queues the label update to the UI thread.
                bridge.message_signal.emit('🗒️ ' + msg)

        def flush(self):
            pass

    writer = Writer()
    writer._bridge = bridge
    sys.stdout = writer
    sys.stderr = writer
