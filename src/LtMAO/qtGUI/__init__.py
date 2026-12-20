from PySide6.QtCore import (
    Qt, 
    QEvent,
    QTimer,
    QObject,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QPainter,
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
    QScrollArea,
    QSizePolicy,
    QMessageBox,
)

from . import helper, log

# The control module imports every tool page's widget classes. Load it only
# after QApplication exists and the splash has been painted.
from .. import setting
import os.path

qtwidgets = helper.Keeper()


class FastSplash(QWidget):
    """Minimal stand-in for QSplashScreen.

    The first QSplashScreen.show() call blocks for a constant ~1.0 s (measured
    on Windows and Linux with a bare PySide6 script, independent of fonts and
    of any LtMAO code), while a plain top-level QWidget with the same window
    flags shows in a few milliseconds. This keeps QSplashScreen's behaviour:
    a frameless always-on-top window sized to its pixmap and centred on screen.
    """

    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self._pixmap = QPixmap()

    def setPixmap(self, pixmap):
        self._pixmap = pixmap
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, pixmap.hasAlpha())
        self.setFixedSize(pixmap.deviceIndependentSize().toSize())

    def showEvent(self, event):
        screen = self.screen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())
        super().showEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)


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
def show(on_splash=None, on_shown=None):
    """Build and run the GUI.

    on_splash runs once the splash is painted (before the heavy imports);
    on_shown runs after the main window is visible.
    """
    build_app(on_splash, on_shown)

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
        # One multi-purpose icon is used for both the splash and Windows icons.
        'splash': app_icon,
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


def check_version():
    version = qtwidgets.local_version
    if not version:
        print('qtGUI: check_version: Local version is unavailable.')
        return

    import requests

    try:
        remote_file = 'https://raw.githubusercontent.com/BACKSTAB44/LtMAO/ritobin-update/version'
        response = requests.get(remote_file, timeout=(3, 8))
        response.raise_for_status()
        remote_version = response.text.strip()
        if version != remote_version:
            title = (
                f'LtMAO-ritobin-update V{version} - New version found: '
                f'{remote_version}, redownload LtMAO to update.'
            )
            qtwidgets.version_bridge.title_ready.emit(title)
    except Exception as error:
        print(f'qtGUI: check_version: Error: {error}')

    print('qtGUI: Finish: Check version.')
def sync_changelog():
    import requests
    full_changelog_text = ''
    local_file = './pref/changelog.txt'
    try:
        # read online
        url=f'https://api.github.com/repos/BACKSTAB44/LtMAO/commits?sha=ritobin-update&per_page=100'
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
def before_splash():
    set_font()
    qtwidgets.theme_paths = init_theme()
    

def before_main_window():
    global control

    # importlib avoids a package-level name lookup before the submodule exists.
    # This keeps the heavy widget imports deferred until after splash paint.
    from importlib import import_module
    control = import_module('.control', __package__)
    control.qtwidgets = qtwidgets

def after_main_window():
    print('qtGUI: Finish: Build main window.')
    # The log page is created eagerly so logging works from the first frame.
    log.link_main_window(qtwidgets.logbox, qtwidgets.statusbar)

def after_window_shown():
    # Build the selected tool page after the first main-window paint.
    def build_initial_page():
        control.on_page_id_changed(
            True,
            setting.get('qtGUI.page_id', control.all[0].page_id)
        )

    QTimer.singleShot(0, build_initial_page)

    # Run the standard startup checks once the main window is visible.
    helper.SafeThread.start('check_version', check_version)
    helper.SafeThread.start('sync_changelog', sync_changelog)

    def create_launch_shortcut():
        from .. import winLT
        try:
            winLT.Shortcut.create_launch(qtwidgets.theme_paths['appicon'])
        except Exception:
            import traceback
            log_file = './pref/shortcut_error.log'
            with open(log_file, 'w', encoding='utf-8') as output:
                output.write(traceback.format_exc())
            raise

    helper.SafeThread.start('create_launch_shortcut', create_launch_shortcut)


# builds
def build_app(on_splash=None, on_shown=None):
    # Create the lightweight Qt shell first; do not import tool controls yet.
    qtwidgets.app = app = QApplication([])
    qtwidgets.changelog_text = ''
    qtwidgets.changelog_bridge = ChangelogBridge()
    qtwidgets.version_bridge = VersionBridge()
    setup_application_style(app)
    before_splash()

    qtwidgets.splash = splash = FastSplash()
    build_splash_screen(splash)
    splash.show()
    splash.activateWindow()
    # Force the splash paint before the queued main-window construction starts.
    splash.repaint()

    def create_main_window():
        try:
            if on_splash is not None:
                on_splash()
            before_main_window()

            qtwidgets.main_window = window = QMainWindow()
            build_main_window(window)
            after_main_window()

            splash.close()
            window.show()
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

            qtwidgets.splash_label.setText(
                'LtMAO failed to start. See pref/startup_error.log.'
            )
            QMessageBox.critical(
                splash,
                'LtMAO startup error',
                f'{error}\n\nFull details: pref/startup_error.log',
            )
            app.quit()

    # app.exec() begins processing events before this callback performs the
    # heavier control import and constructs the main window.
    QTimer.singleShot(0, create_main_window)
    app.exec()

def build_splash_screen(splash: FastSplash):
    pixmap = QPixmap(qtwidgets.theme_paths['splash']).scaled(400, 400, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    splash.setPixmap(pixmap)
    layout = QVBoxLayout()
    label = QLabel()
    qtwidgets.splash_label = label
    label.setStyleSheet('background-color: rgba(0, 0, 0, 127); color: rgba(255, 255, 255, 255);')
    layout.addWidget(label, stretch=1, alignment=Qt.AlignmentFlag.AlignBottom)
    splash.setLayout(layout)
    log.link_splash(label)
    print('qtGUI: Finish: Build splash screen.')

def build_main_window(window: QMainWindow):
    # Read the local version before constructing the title bar, so the first
    # visible frame already includes it. The online check runs independently.
    qtwidgets.local_version = read_local_version()

    geometry = setting.get('qtGUI.geometry', [0, 0, 1280, 720])
    window.setGeometry(*geometry)
    window.setWindowIcon(QIcon(qtwidgets.theme_paths['appicon']))
    window.setWindowFlags(Qt.Window|Qt.FramelessWindowHint|Qt.WindowMinMaxButtonsHint)
    #window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) this fuck up f3d for some reason
    window.setContentsMargins(0, 0, 0, 0)
    window.setStyleSheet(qtwidgets.window_stylesheet)
    # Decode and attach the current theme background before showing the
    # window. The splash remains visible throughout this short operation.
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
    # Create grips after the central widget so their hitboxes stay on top.
    build_grips(window)

    # events
    def changeEvent(event):
        if event.type() == QEvent.Type.WindowStateChange:
            if window.windowState() == Qt.WindowState.WindowNoState and qtwidgets.main_window.remember_maximized_state:
                qtwidgets.main_window.showMaximized()
                qtwidgets.main_window.remember_maximized_state = False
            if window.windowState() == Qt.WindowState.WindowMaximized:
                qtwidgets.nor_button.setVisible(True)
                qtwidgets.max_button.setVisible(False)
            else:
                qtwidgets.nor_button.setVisible(False)
                qtwidgets.max_button.setVisible(True)
        event.accept()
    window.changeEvent = changeEvent
    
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
            geometry = window.geometry()
            setting.set(
                'qtGUI.geometry',
                [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
            )
            setting.save()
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
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    # icon
    pixmap = QPixmap(qtwidgets.theme_paths['titlebaricon']).scaled(118, 40, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    qtwidgets.icon_label = icon_label = QLabel(pixmap=pixmap)
    layout.addWidget(icon_label, stretch=3)

    # icon
    version = qtwidgets.local_version
    title = f'LtMAO-ritobin-update V{version}' if version else 'LtMAO-ritobin-update'
    qtwidgets.title_label = title_label = QLabel(title)
    title_label.setStyleSheet('background-color: rgba(0, 0, 0, 127)')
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

    # tray
    qtwidgets.tray_icon = tray_icon = QSystemTrayIcon()
    tray_icon.setIcon(QIcon(qtwidgets.theme_paths['appicon']))
    tray_button = QToolButton()
    tray_button.setText('🟣 Tray')
    tray_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout.addWidget(tray_button, stretch=3)
    def show_tray_cmd(reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            qtwidgets.main_window.show()
            tray_icon.hide()
    tray_icon.activated.connect(show_tray_cmd)
    def hide_tray_cmd(event):
        qtwidgets.main_window.hide()
        tray_icon.show()
    tray_button.clicked.connect(hide_tray_cmd)
    # min
    min_button = QToolButton()
    min_button.setText('🟢 Minimize')
    min_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    qtwidgets.main_window.remember_maximized_state = False
    def min_button_cmd(event):
        if qtwidgets.main_window.windowState() == Qt.WindowState.WindowMaximized:
            qtwidgets.main_window.showNormal()
            qtwidgets.main_window.remember_maximized_state = True
        qtwidgets.main_window.showMinimized()
    min_button.clicked.connect(min_button_cmd)
    layout.addWidget(min_button, stretch=3)
    # nor
    qtwidgets.nor_button = nor_button = QToolButton()
    nor_button.setText('🟡 Restore')
    nor_button.setVisible(False)
    nor_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    nor_button.clicked.connect(qtwidgets.main_window.showNormal)
    layout.addWidget(nor_button, stretch=3)
    # max
    qtwidgets.max_button = max_button = QToolButton()
    max_button.setText('🔵 Maximize')
    max_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    max_button.clicked.connect(qtwidgets.main_window.showMaximized)
    layout.addWidget(max_button, stretch=3)
    # close
    close_button = QToolButton()
    close_button.setText('🔴 Close')
    close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    close_button.clicked.connect(qtwidgets.app.quit)
    layout.addWidget(close_button, stretch=3)

    # Fill the complete title bar so hover hitboxes reach the window's top edge.
    for titlebar_button in (
        update_hashes_button,
        tray_button,
        min_button,
        nor_button,
        max_button,
        close_button,
    ):
        titlebar_button.setFixedHeight(widget.height())
        titlebar_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )

    # events
    def mousePressEvent(event):
        if event.button() == Qt.MouseButton.LeftButton:
            widget.initial_pos = event.position().toPoint()
        event.accept()
    widget.mousePressEvent = mousePressEvent
    
    def mouseMoveEvent(event):
        if widget.initial_pos is not None:
            delta = event.position().toPoint() - widget.initial_pos
            widget.window().move(
                widget.window().x() + delta.x(),
                widget.window().y() + delta.y(),
            )
        event.accept()
    widget.mouseMoveEvent = mouseMoveEvent

    def mouseReleaseEvent(event):
        widget.initial_pos = None
        geometry = qtwidgets.main_window.geometry()
        setting.set('qtGUI.geometry', [geometry.x(), geometry.y(), geometry.width(), geometry.height()])
        setting.save()
        event.accept()
    widget.mouseReleaseEvent = mouseReleaseEvent

    def mouseDoubleClickEvent(event):
        if qtwidgets.main_window.isMaximized():
            qtwidgets.main_window.showNormal()
        else:
            qtwidgets.main_window.showMaximized()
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
        # Isolate each tool page's minimum-size hints so page contents
        # cannot resize the top-level window when switched into view.
        content_widget = QWidget()
        content_widget.setMinimumWidth(0)
        content_widget.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Expanding,
        )
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setMinimumWidth(0)
        scroll_area.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        scroll_area.setWidget(content_widget)
        scroll_area.setVisible(False)
        c.content = content_widget
        c.container = scroll_area
        layout.addWidget(scroll_area, stretch=99)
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
    setting_button.setText('⚙️ Setting')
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