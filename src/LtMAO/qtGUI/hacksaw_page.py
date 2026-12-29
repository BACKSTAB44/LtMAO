"""The Hacksaw tab: recolour the VFX of one BIN.

The layout of the tools follows Hacksaw (TheMartynasXS) and Quartz (QUARTZ, see
../hacksaw_quartz_license.txt); everything is drawn with LtMAO's own theme.
"""
import colorsys
import os
import random
import traceback
from struct import pack

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QImage, QKeySequence, QLinearGradient, QPainter, QPen, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStyledItemDelegate, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from . import helper
from .. import hacksaw, setting

SLOT_COLUMNS = {column: slot for column, slot in enumerate(hacksaw.SLOTS, start=1)}
BLEND_COLUMN = len(hacksaw.SLOTS) + 1
ON_COLUMN = BLEND_COLUMN + 1
DEFAULT_PALETTE = ((1.0, 0.25, 0.25, 1.0), (0.25, 0.45, 1.0, 1.0))


def qcolor(rgba):
    """Opaque preview colour; values above 1 (HDR) are clamped."""
    return QColor.fromRgbF(*(hacksaw.clamp(value) for value in rgba[:3]))


def to_hex(rgba):
    return qcolor(rgba).name()


def pick_color(rgba, title, alpha=False):
    """Colour dialog with a hex field. Returns rgba or None."""
    dialog = QColorDialog()     # no parent: keep the page theme off the dialog
    dialog.setWindowTitle(title)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
    if alpha:
        dialog.setOption(QColorDialog.ColorDialogOption.ShowAlphaChannel)
    initial = qcolor(rgba)
    initial.setAlphaF(hacksaw.clamp(rgba[3]))
    dialog.setCurrentColor(initial)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    color = dialog.currentColor()
    if color.rgba() == initial.rgba():
        return None     # unchanged: keep the exact (maybe HDR) values
    return color.redF(), color.greenF(), color.blueF(), color.alphaF() if alpha else rgba[3]


def paint_keys(painter, rect, colors):
    """One colour as a block, several as a gradient."""
    if len(colors) == 1:
        painter.fillRect(rect, qcolor(colors[0]))
    else:
        gradient = QLinearGradient(rect.left(), 0, rect.right(), 0)
        last = len(colors) - 1
        for index, rgba in enumerate(colors):
            gradient.setColorAt(index / last, qcolor(rgba))
        painter.fillRect(rect, gradient)


class ColorStrip(QWidget):
    """A row of clickable colour blocks."""
    clicked = Signal(int)
    menu_requested = Signal(int, object)

    def __init__(self, gradient=True):
        super().__init__()
        self.colors = []
        self.gradient = gradient
        self.setMinimumSize(60, 30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_colors(self, colors, gradient=None):
        self.colors = list(colors)
        if gradient is not None:
            self.gradient = gradient
        self.update()

    def index_at(self, x):
        if not self.colors:
            return -1
        return min(int(x * len(self.colors) / max(self.width(), 1)), len(self.colors) - 1)

    def paintEvent(self, event):
        if not self.colors:
            return
        painter = QPainter(self)
        count = len(self.colors)
        height = self.height() - (8 if self.gradient and count > 1 else 0)
        for index, rgba in enumerate(self.colors):
            left = index * self.width() // count
            right = (index + 1) * self.width() // count
            painter.fillRect(left, 0, right - left - 1, height, qcolor(rgba))
        if height < self.height():
            paint_keys(painter, QRect(0, height + 2, self.width() - 1, 6), self.colors)

    def mousePressEvent(self, event):
        index = self.index_at(event.position().x())
        if index < 0:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(index, event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(index)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self.index_at(event.pos().x())
            if index >= 0:
                self.setToolTip(f'{to_hex(self.colors[index])}  (click to change)')
        return super().event(event)


class CellDelegate(QStyledItemDelegate):
    """Draws the colour, blend mode and on/off cells straight from the BIN."""

    def __init__(self, page):
        super().__init__(page.tree)
        self.page = page

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        column = index.column()
        if column == 0:
            return
        kind, target = self.page.row_of(self.page.tree.itemFromIndex(index))
        rect = option.rect.adjusted(3, 4, -3, -4)
        painter.save()
        if column in SLOT_COLUMNS:
            colors = self.page.cell_colors(kind, target, SLOT_COLUMNS[column])
            if colors:
                paint_keys(painter, rect, colors)
                painter.setPen(QPen(QColor(110, 110, 110)))
                painter.drawRect(rect)
        elif kind == 'emitter':
            text = str(target.blend_mode) if column == BLEND_COLUMN else (
                '✔' if target.enabled else '✖')
            painter.setPen(QColor(235, 235, 235) if column == BLEND_COLUMN or target.enabled
                           else QColor(255, 110, 110))
            painter.drawText(option.rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(size.height(), 24))


class KeyDialog(QDialog):
    """Edit the single colours of one property."""

    def __init__(self, page, title, prop):
        super().__init__()
        self.page = page
        self.prop = prop
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(320, 360)
        layout = QVBoxLayout(self)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        rows = QVBoxLayout(content)
        self.buttons = []
        for index, key in enumerate(prop.keys()):
            button = QPushButton()
            button.setMinimumHeight(28)
            button.clicked.connect(lambda _=False, i=index: self.edit(i))
            rows.addWidget(button)
            self.buttons.append(button)
        rows.addStretch()
        area.setWidget(content)
        layout.addWidget(area)
        close = QPushButton('Close')
        close.clicked.connect(self.accept)
        layout.addWidget(close)
        self.refresh()

    def refresh(self):
        for button, key in zip(self.buttons, self.prop.keys()):
            rgba = key.rgba
            name = 'Constant' if key.is_constant else f'Time {key.time:.2f}'
            text = 'black' if qcolor(rgba).lightnessF() > 0.55 else 'white'
            button.setText(f'{name}   {to_hex(rgba)}   alpha {rgba[3]:.2f}')
            button.setStyleSheet(f'background-color: {to_hex(rgba)}; color: {text};')

    def edit(self, index):
        rgba = pick_color(self.prop.keys()[index].rgba, 'Key colour', alpha=True)
        if rgba is not None:
            self.page.document.set_key(self.prop, index, rgba)
            self.refresh()
            self.page.after_edit()


class Loader(QObject):
    done = Signal(object, str)


def _dds_bytes(width, height, fourcc, data):
    header = pack('<4s7I44x', b'DDS ', 124, 0x1007, height, width, 0, 0, 0)
    header += pack('<2I4s5I', 32, 4, fourcc, 0, 0, 0, 0, 0)
    header += pack('<4I4x', 0x1000, 0, 0, 0)
    return header + data


def load_preview(path, size=256):
    """(QImage, "width x height format") of a texture file."""
    from io import BytesIO
    from PIL import Image
    from ..pyRitoFile.tex import TEX, TEXFormat

    if path.lower().endswith('.tex') or _has_signature(path, b'TEX\0'):
        tex = TEX().read(path)
        width, height = tex.width, tex.height
        level = 0
        if tex.mipmaps:
            # Mipmaps are stored smallest first.
            while level + 1 < len(tex.data) and max(width, height) >> (level + 1) >= size:
                level += 1
        data = tex.data[-1 - level]
        w, h = max(width >> level, 1), max(height >> level, 1)
        if tex.format == TEXFormat.BGRA8:
            image = Image.frombytes('RGBA', (w, h), data, 'raw', 'BGRA')
        elif tex.format in (TEXFormat.DXT1, TEXFormat.DXT5):
            fourcc = b'DXT1' if tex.format == TEXFormat.DXT1 else b'DXT5'
            image = Image.open(BytesIO(_dds_bytes(w, h, fourcc, data)))
        else:
            raise ValueError(f'No preview for {tex.format.name}')
        info = f'{width} x {height} {tex.format.name}'
    else:
        image = Image.open(path)
        info = f'{image.width} x {image.height} {image.format}'
    image = image.convert('RGBA')
    image.thumbnail((size, size))
    raw = image.tobytes('raw', 'RGBA')
    return QImage(raw, image.width, image.height, image.width * 4,
                  QImage.Format.Format_RGBA8888).copy(), info


def _has_signature(path, signature):
    with open(path, 'rb') as source:
        return source.read(len(signature)) == signature


def tool_button(text, command, tooltip=''):
    button = QToolButton()
    button.setText(text)
    button.setToolTip(tooltip)
    button.clicked.connect(lambda _=False: command())
    return button


class HacksawPage(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.document = None
        self.loading = False
        self.asking = False     # the "Save changes?" question is open
        self.rows = []          # (kind, object) by row number
        self.search_text = {}   # row number -> lower case text to search in
        self.palette = hacksaw.even_palette(DEFAULT_PALETTE)
        self.filter_colors = [(1.0, 0.0, 0.0, 1.0)]
        self.loader = Loader()
        self.loader.done.connect(self.on_loaded, Qt.ConnectionType.QueuedConnection)
        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(self.update_status)
        self.build()
        self.restore_state()
        self.update_palette()
        self.update_buttons()
        helper.close_checks.append(self.ask_save)

    # ---------------------------------------------------------------- layout

    def build(self):
        layout = QVBoxLayout()

        # file
        row = QHBoxLayout()
        row.addWidget(tool_button('📂 Open BIN', self.open_dialog))
        self.save_button = tool_button('💾 Save', self.save, 'Save into the opened BIN (Ctrl+S)')
        self.undo_button = tool_button('↩️ Undo', self.undo, 'Ctrl+Z')
        self.redo_button = tool_button('↪️ Redo', self.redo, 'Ctrl+Y')
        self.old_button = tool_button(
            '🕰️ Old colors', self.copy_from_old,
            'Take the colours from an older version of this BIN (matched by particle and emitter name)')
        for button in (self.save_button, self.undo_button, self.redo_button, self.old_button):
            row.addWidget(button)
        self.path_line = QLineEdit()
        self.path_line.setReadOnly(True)
        self.path_line.setMinimumWidth(60)
        self.path_line.setAcceptDrops(False)
        self.path_line.setPlaceholderText('Open or drop a BIN with VFX here')
        row.addWidget(self.path_line, stretch=1)
        self.backup_box = QCheckBox('💿 Backup')
        self.backup_box.setToolTip('Keep the BIN as it was before the first save: hs_backup_<name>.bin')
        self.backup_box.setChecked(True)
        row.addWidget(self.backup_box)
        layout.addLayout(row)

        # mode and palette
        row = QHBoxLayout()
        self.mode_box = QComboBox()
        for key, name in hacksaw.MODES:
            self.mode_box.addItem(name, key)
        self.mode_box.setMinimumHeight(30)
        self.mode_box.currentIndexChanged.connect(lambda _: self.update_mode())
        row.addWidget(self.mode_box)

        self.palette_area = QWidget()
        area = QHBoxLayout(self.palette_area)
        area.setContentsMargins(0, 0, 0, 0)
        self.strip = ColorStrip()
        self.strip.clicked.connect(self.edit_palette_color)
        self.strip.menu_requested.connect(self.palette_color_menu)
        area.addWidget(self.strip, stretch=1)
        self.count_box = QSpinBox()
        self.count_box.setRange(1, hacksaw.MAX_PALETTE_COLORS)
        self.count_box.setSuffix(' colors')
        self.count_box.setMinimumHeight(30)
        self.count_box.valueChanged.connect(self.set_color_count)
        area.addWidget(self.count_box)
        palette_button = QToolButton()
        palette_button.setText('🎨 Palette')
        palette_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.palette_menu = QMenu(palette_button)
        self.palette_menu.aboutToShow.connect(self.fill_palette_menu)
        palette_button.setMenu(self.palette_menu)
        area.addWidget(palette_button)
        row.addWidget(self.palette_area, stretch=1)

        self.hsl_area = QWidget()
        area = QHBoxLayout(self.hsl_area)
        area.setContentsMargins(0, 0, 0, 0)
        self.hue_slider = self.slider(area, 'Hue', -180, 180)
        self.saturation_slider = self.slider(area, 'Saturation', -100, 100)
        self.lightness_slider = self.slider(area, 'Lightness', -100, 100)
        row.addWidget(self.hsl_area, stretch=1)

        self.target_hue_area = QWidget()
        area = QHBoxLayout(self.target_hue_area)
        area.setContentsMargins(0, 0, 0, 0)
        self.target_hue_slider = self.slider(area, 'Target hue', 0, 360)
        self.hue_preview = QLabel()
        self.hue_preview.setFixedSize(30, 30)
        area.addWidget(self.hue_preview)
        self.target_hue_slider.valueChanged.connect(lambda _: self.update_hue_preview())
        row.addWidget(self.target_hue_area, stretch=1)
        self.mode_spacer = QWidget()
        row.addWidget(self.mode_spacer, stretch=1)

        self.recolor_button = tool_button('🖌️ Recolor checked', self.recolor)
        row.addWidget(self.recolor_button)
        layout.addLayout(row)

        # targets and filters
        row = QHBoxLayout()
        self.slot_boxes = {}
        for slot in hacksaw.SLOTS:
            box = QCheckBox(slot)
            box.setToolTip(f'Recolor the {hacksaw.SLOT_NAMES[slot].lower()}')
            box.setChecked(True)
            self.slot_boxes[slot] = box
            row.addWidget(box)
        self.ignore_box = QCheckBox('Ignore black/white')
        self.ignore_box.setToolTip('Leave pure black and pure white as they are')
        self.ignore_box.setChecked(True)
        row.addWidget(self.ignore_box)
        self.filter_box = QCheckBox('Only colors like')
        self.filter_box.setToolTip('Recolor only the colours close to the ones picked here')
        row.addWidget(self.filter_box)
        self.filter_area = QWidget()
        area = QHBoxLayout(self.filter_area)
        area.setContentsMargins(0, 0, 0, 0)
        self.filter_strip = ColorStrip(gradient=False)
        self.filter_strip.clicked.connect(self.edit_filter_color)
        self.filter_strip.menu_requested.connect(lambda index, _: self.remove_filter_color(index))
        area.addWidget(self.filter_strip, stretch=1)
        add = tool_button('➕', self.add_filter_color, 'Add a colour (right click a colour to remove it)')
        area.addWidget(add)
        self.tolerance_slider = self.slider(area, 'Tolerance', 0, 100)
        self.tolerance_slider.setValue(30)
        self.filter_box.toggled.connect(self.filter_area.setVisible)
        self.filter_area.setVisible(False)
        row.addWidget(self.filter_area, stretch=1)
        row.addStretch()
        layout.addLayout(row)

        # search and selection
        row = QHBoxLayout()
        self.search_line = QLineEdit()
        self.search_line.setPlaceholderText('🔍 Search particle, emitter or texture')
        self.search_line.setAcceptDrops(False)
        self.search_line.textChanged.connect(lambda _: self.apply_search())
        row.addWidget(self.search_line, stretch=1)
        row.addWidget(tool_button(
            'Select All', self.select_all,
            'Check everything shown, except distortion emitters and non-colour material values'))
        row.addWidget(tool_button('Select None', self.select_none))
        layout.addLayout(row)

        # tree and textures
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(ON_COLUMN + 1)
        self.tree.setHeaderLabels(['Name', *hacksaw.SLOTS, 'BM', 'ON'])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(30)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, ON_COLUMN + 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.tree.setColumnWidth(column, 48 if column in SLOT_COLUMNS else 34)
        self.tree.setUniformRowHeights(True)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        self.tree.setItemDelegate(CellDelegate(self))
        self.tree.itemChanged.connect(lambda *_: self.status_timer.start(0))
        self.tree.itemClicked.connect(self.on_click)
        self.tree.itemDoubleClicked.connect(self.on_double_click)
        self.tree.currentItemChanged.connect(lambda item, _: self.show_assets(item))
        splitter.addWidget(self.tree)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(QLabel('🖼️ Textures and meshes'))
        self.asset_list = QListWidget()
        self.asset_list.setTextElideMode(Qt.TextElideMode.ElideLeft)
        self.asset_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.asset_list.currentRowChanged.connect(self.show_preview)
        self.asset_list.itemDoubleClicked.connect(self.copy_asset)
        side_layout.addWidget(self.asset_list, stretch=1)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Ignored: a picture must not make the window impossible to shrink.
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.preview.setMinimumHeight(40)
        side_layout.addWidget(self.preview, stretch=1)
        self.preview_info = QLabel()
        self.preview_info.setMinimumWidth(1)
        side_layout.addWidget(self.preview_info)
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([750, 250])
        layout.addWidget(splitter, stretch=1)

        self.status = QLabel()
        self.status.setMinimumWidth(1)
        layout.addWidget(self.status)
        self.widget.setLayout(layout)

        for sequence, command in (
            (QKeySequence.StandardKey.Undo, self.undo),
            (QKeySequence.StandardKey.Redo, self.redo),
            (QKeySequence('Ctrl+Y'), self.redo),
            (QKeySequence.StandardKey.Save, self.save),
        ):
            shortcut = QShortcut(sequence, self.widget)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(command)

        helper.link_dnd_cmd(self.widget, self.drop)
        self.update_mode()
        self.update_filter()
        self.update_hue_preview()

    def slider(self, layout, name, low, high):
        label = QLabel()
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setMinimumWidth(40)

        def show(value):
            label.setText(f'{name} {value}')
        slider.valueChanged.connect(show)
        show(slider.value())
        layout.addWidget(label)
        layout.addWidget(slider, stretch=1)
        return slider

    # ---------------------------------------------------------------- settings

    def restore_state(self):
        state = setting.get('hacksaw.state', {})
        try:
            if state.get('palette'):
                self.palette = [(tuple(stop[:4]), stop[4]) for stop in state['palette']]
            index = self.mode_box.findData(state.get('mode', 'random'))
            self.mode_box.setCurrentIndex(max(index, 0))
            for slot, box in self.slot_boxes.items():
                box.setChecked(slot in state.get('slots', hacksaw.SLOTS))
            self.ignore_box.setChecked(state.get('ignore_black_white', True))
            self.backup_box.setChecked(state.get('backup', True))
        except (AttributeError, IndexError, TypeError):
            self.palette = hacksaw.even_palette(DEFAULT_PALETTE)

    def store_state(self):
        setting.set('hacksaw.state', {
            'palette': [[*rgba, time] for rgba, time in self.palette],
            'mode': self.mode_box.currentData(),
            'slots': [slot for slot, box in self.slot_boxes.items() if box.isChecked()],
            'ignore_black_white': self.ignore_box.isChecked(),
            'backup': self.backup_box.isChecked(),
        })
        setting.save()

    # ---------------------------------------------------------------- palette

    def update_mode(self):
        mode = self.mode_box.currentData()
        self.palette_area.setVisible(mode in hacksaw.PALETTE_MODES)
        self.hsl_area.setVisible(mode == 'shift')
        self.target_hue_area.setVisible(mode == 'shift_hue')
        self.mode_spacer.setVisible(mode == 'inverse')
        if hasattr(self, 'strip'):
            self.strip.set_colors(
                [rgba for rgba, _ in self.palette], gradient=mode in ('linear', 'override'))

    def update_palette(self):
        self.count_box.blockSignals(True)
        self.count_box.setValue(len(self.palette))
        self.count_box.blockSignals(False)
        self.update_mode()

    def update_hue_preview(self):
        color = QColor.fromHsvF((self.target_hue_slider.value() % 360) / 360, 1.0, 1.0)
        self.hue_preview.setStyleSheet(f'background-color: {color.name()};')

    def edit_palette_color(self, index):
        rgba, time = self.palette[index]
        new = pick_color(rgba, f'Palette colour {index + 1}')
        if new is not None:
            self.palette[index] = (new, time)
            self.update_palette()

    def palette_color_menu(self, index, position):
        menu = QMenu()
        menu.addAction('Copy hex', lambda: helper_clipboard(to_hex(self.palette[index][0])))
        menu.addAction('Paste hex', lambda: self.paste_hex(index))
        remove = menu.addAction('Remove', lambda: self.set_colors(
            [rgba for i, (rgba, _) in enumerate(self.palette) if i != index]))
        remove.setEnabled(len(self.palette) > 1)
        menu.exec(position)

    def paste_hex(self, index):
        from PySide6.QtWidgets import QApplication
        try:
            rgba = hacksaw.hex_to_rgba(QApplication.clipboard().text())
        except ValueError:
            self.message('The clipboard does not hold a hex colour like #ff8800.')
            return
        self.palette[index] = (rgba, self.palette[index][1])
        self.update_palette()

    def set_colors(self, colors):
        self.palette = hacksaw.even_palette(colors)
        self.update_palette()

    def set_color_count(self, count):
        colors = [rgba for rgba, _ in self.palette][:count]
        while len(colors) < count:
            # Same family as the last colour, one step further round the wheel.
            h, s, l = hacksaw.to_hsl(colors[-1])
            new = hacksaw.from_hsl(
                (h + 0.12) % 1.0, hacksaw.clamp(s, 0.4, 1.0), hacksaw.clamp(l, 0.3, 0.8))
            colors.append((*new, 1.0))
        self.set_colors(colors)

    def fill_palette_menu(self):
        menu = self.palette_menu
        menu.clear()
        menu.addAction('💾 Save palette…', self.save_palette)
        try:
            saved = hacksaw.load_palettes()
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            menu.addAction(f'Saved palettes are unreadable: {error}').setEnabled(False)
            saved = {}
        load = menu.addMenu('📂 Load')
        delete = menu.addMenu('🗑️ Delete')
        load.setEnabled(bool(saved))
        delete.setEnabled(bool(saved))
        for name, stops in saved.items():
            label = name.replace('&', '&&')
            load.addAction(label, lambda stops=stops: self.use_stops(stops))
            delete.addAction(label, lambda name=name: self.delete_palette(name))
        menu.addAction('Import from file…', self.import_palettes)
        export = menu.addAction('Export saved palettes…', self.export_palettes)
        export.setEnabled(bool(saved))
        menu.addSeparator()
        colors = [rgba for rgba, _ in self.palette]
        menu.addAction('Reverse', lambda: self.set_colors(colors[::-1]))
        menu.addAction('Rotate', lambda: self.set_colors(colors[-1:] + colors[:-1]))
        menu.addAction('Invert', lambda: self.set_colors(
            [(*(1.0 - hacksaw.clamp(v) for v in rgba[:3]), rgba[3]) for rgba in colors]))
        menu.addAction('Randomize', lambda: self.set_colors(
            [(*colorsys.hsv_to_rgb(random.random(), random.uniform(0.6, 1.0),
                                   random.uniform(0.7, 1.0)), 1.0) for _ in colors]))

    def use_stops(self, stops):
        self.palette = list(stops)
        self.update_palette()

    def save_palette(self):
        name, ok = QInputDialog.getText(None, 'Save palette', 'Name:')
        name = name.strip()
        if ok and name:
            self.change_saved(lambda saved: saved.__setitem__(name, self.palette))

    def delete_palette(self, name):
        self.change_saved(lambda saved: saved.pop(name, None))

    def change_saved(self, change):
        try:
            saved = hacksaw.load_palettes()
            change(saved)
            hacksaw.write_palette_file(hacksaw.PALETTE_FILE, saved)
        except Exception as error:
            self.report('Could not update the saved palettes', error)

    def import_palettes(self):
        path, _ = QFileDialog.getOpenFileName(self.widget, 'Import palettes', '', 'Palette JSON (*.json)')
        if not path:
            return
        try:
            imported = hacksaw.read_palette_file(path)
        except Exception as error:
            self.report('Could not read that palette file', error)
            return
        if not imported:
            self.message('No palettes in that file.')
            return
        self.change_saved(lambda saved: saved.update(imported))
        self.use_stops(next(iter(imported.values())))
        self.message(f'Imported {len(imported)} palette(s).')

    def export_palettes(self):
        path, _ = QFileDialog.getSaveFileName(
            self.widget, 'Export palettes', 'palettes.json', 'Palette JSON (*.json)')
        if not path:
            return
        try:
            hacksaw.write_palette_file(path, hacksaw.load_palettes())
        except Exception as error:
            self.report('Could not export the palettes', error)

    # ---------------------------------------------------------------- filter

    def update_filter(self):
        self.filter_strip.set_colors(self.filter_colors)

    def edit_filter_color(self, index):
        new = pick_color(self.filter_colors[index], 'Filter colour')
        if new is not None:
            self.filter_colors[index] = new
            self.update_filter()

    def add_filter_color(self):
        if len(self.filter_colors) < 6:
            new = pick_color((0.0, 0.0, 1.0, 1.0), 'Filter colour')
            if new is not None:
                self.filter_colors.append(new)
                self.update_filter()

    def remove_filter_color(self, index):
        if len(self.filter_colors) > 1:
            del self.filter_colors[index]
            self.update_filter()

    # ---------------------------------------------------------------- loading

    def message(self, text):
        self.status.setText(text)

    def report(self, what, error):
        print(traceback.format_exc())
        self.message(f'❌ {what}: {error}')

    def confirm(self, text):
        return QMessageBox.question(
            self.widget, 'Hacksaw', text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def ask_save(self):
        """Offer to save unsaved changes. False means: stay on this BIN."""
        document = self.document
        if self.loading or not document or not document.dirty:
            return True
        if self.asking:
            return False
        window = self.widget.window()
        if (not window.isVisible() or window.isMinimized()) and \
                hasattr(window, 'restore_from_tray'):
            window.restore_from_tray()
        buttons = QMessageBox.StandardButton
        self.asking = True
        try:
            answer = QMessageBox.question(
                window, 'Hacksaw',
                f'Save changes to {os.path.basename(document.path)}?',
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
            if answer == buttons.Discard:
                return True
            if answer != buttons.Save:
                return False
            if self.save():
                return True
            if document.dirty:
                QMessageBox.warning(window, 'Hacksaw', 'The changes were not saved.\n'
                                    + self.status.text())
            return False
        finally:
            self.asking = False

    def drop(self, paths):
        bins = [path for path in paths if path.lower().endswith('.bin') and os.path.isfile(path)]
        if bins:
            self.open(bins[0])
        else:
            self.message('Drop a .bin file.')

    def open_dialog(self):
        start = os.path.dirname(self.document.path) if self.document else \
            setting.get('hacksaw.folder', '')
        path, _ = QFileDialog.getOpenFileName(self.widget, 'Open BIN', start, 'BIN (*.bin)')
        if path:
            self.open(path)

    def open(self, path):
        if self.loading:
            return
        if not self.ask_save():
            return

        def load():
            try:
                document = hacksaw.Document(path)
            except Exception as error:
                print(traceback.format_exc())
                self.loader.done.emit(None, f'{type(error).__name__}: {error}')
                return
            try:
                document.resolve_names()
            except Exception:
                # Names are only for display.
                print(traceback.format_exc())
            self.loader.done.emit(document, '')

        self.loading = True
        self.update_buttons()
        self.message(f'⏳ Loading {os.path.basename(path)}…')
        if not helper.SafeThread.start('hacksaw', load):
            self.loading = False
            self.update_buttons()

    def on_loaded(self, document, error):
        self.loading = False
        if document is None:
            self.update_buttons()
            self.message(f'❌ Could not open the BIN: {error}')
            return
        self.document = document
        self.path_line.setText(document.path)
        setting.set('hacksaw.folder', os.path.dirname(document.path))
        setting.save()
        self.fill_tree()
        self.update_buttons()
        print(f'hacksaw: Finish: Open {document.path}.')

    def add_row(self, parent, kind, target, text, search):
        item = QTreeWidgetItem(parent, [text])
        number = len(self.rows)
        self.rows.append((kind, target))
        item.setData(0, Qt.ItemDataRole.UserRole, number)
        flags = item.flags() | Qt.ItemFlag.ItemIsUserCheckable
        if kind in ('system', 'material'):
            flags |= Qt.ItemFlag.ItemIsAutoTristate
        item.setFlags(flags)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        item.setToolTip(0, text)
        self.search_text[number] = search.lower()
        return item

    def row_of(self, item):
        return self.rows[item.data(0, Qt.ItemDataRole.UserRole)]

    def asset_text(self, owner):
        return ' '.join(self.document.resolver.name_of(asset) for asset in owner.assets())

    def fill_tree(self):
        self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        self.rows, self.search_text = [], {}
        root = self.tree.invisibleRootItem()
        for system in self.document.systems:
            parent = self.add_row(root, 'system', system, system.name, system.name)
            for emitter in system.emitters:
                self.add_row(parent, 'emitter', emitter, emitter.name,
                             f'{emitter.name} {self.asset_text(emitter)}')
        for material in self.document.materials:
            parent = self.add_row(root, 'material', material, f'🧱 {material.name}',
                                  f'{material.name} {self.asset_text(material)}')
            for param in material.params:
                self.add_row(parent, 'param', param, param.name, param.name)
        self.tree.expandAll()
        self.tree.setUpdatesEnabled(True)
        self.tree.blockSignals(False)
        self.asset_list.clear()
        self.show_preview(-1)
        self.apply_search()

    def apply_search(self):
        text = self.search_line.text().strip().lower()
        for index in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(index)
            own = text in self.search_text[parent.data(0, Qt.ItemDataRole.UserRole)]
            shown = False
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                visible = own or text in self.search_text[child.data(0, Qt.ItemDataRole.UserRole)]
                child.setHidden(not visible)
                shown = shown or visible
            parent.setHidden(not (own or shown))
        self.update_status()

    # ---------------------------------------------------------------- selection

    def children(self, only_visible=True):
        """Every emitter and material value item."""
        for index in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(index)
            if only_visible and parent.isHidden():
                continue
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                if not (only_visible and child.isHidden()):
                    yield child

    def checked(self, kind):
        """Checked rows that the search does not hide."""
        result = []
        for item in self.children():
            row_kind, target = self.row_of(item)
            if row_kind == kind and item.checkState(0) == Qt.CheckState.Checked:
                result.append(target)
        return result

    def select_all(self):
        for item in self.children():
            kind, target = self.row_of(item)
            wanted = target.is_color if kind == 'param' else not hacksaw.is_distortion(target.name)
            item.setCheckState(0, Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked)

    def select_none(self):
        for item in self.children(only_visible=False):
            item.setCheckState(0, Qt.CheckState.Unchecked)

    def update_status(self):
        if not self.document:
            return
        emitters = len(self.document.emitters())
        text = f'{len(self.document.systems)} particles, {emitters} emitters'
        if self.document.materials:
            text += f', {len(self.document.materials)} materials'
        text += f'  ·  {len(self.checked("emitter"))} emitters checked'
        params = len(self.checked('param'))
        if params:
            text += f', {params} material values checked'
        if not emitters and not self.document.materials:
            text = 'This BIN has no VFX or material colours. Open the BIN that holds the particles.'
        self.message(text)

    # ---------------------------------------------------------------- cells

    def cell_colors(self, kind, target, slot):
        if kind == 'emitter':
            props = target.colors.get(slot, ())
        elif kind == 'param' and slot == 'Color':
            props = (target.prop,)
        else:
            return []
        return [key.rgba for prop in props for key in prop.display_keys()]

    def on_click(self, item, column):
        kind, target = self.row_of(item)
        if column not in (BLEND_COLUMN, ON_COLUMN):
            return
        if kind == 'emitter':
            emitters = [target]
        elif kind == 'system':
            emitters = target.emitters
        else:
            return
        if column == ON_COLUMN:
            self.document.set_enabled(emitters, not any(e.enabled for e in emitters))
            self.after_edit()
        else:
            menu = self.blend_menu(QMenu(), emitters)
            menu.exec(self.tree.cursor().pos())

    def blend_menu(self, menu, emitters):
        def apply(mode):
            self.document.set_blend_mode(emitters, mode)
            self.after_edit()
        for mode, name in enumerate(hacksaw.BLEND_MODE_NAMES):
            menu.addAction(f'{mode}  {name}', lambda mode=mode: apply(mode))
        return menu

    def on_double_click(self, item, column):
        kind, target = self.row_of(item)
        if column not in SLOT_COLUMNS:
            return
        slot = SLOT_COLUMNS[column]
        if kind == 'emitter' and slot in target.colors:
            self.edit_prop(f'{target.name} {slot}', target.colors[slot][0])
        elif kind == 'param' and slot == 'Color':
            self.edit_prop(target.name, target.prop)

    def edit_prop(self, title, prop):
        KeyDialog(self, title, prop).exec()

    def use_as_palette(self, prop):
        keys = prop.display_keys()[:hacksaw.MAX_PALETTE_COLORS]
        stops = [(tuple(hacksaw.clamp(v) for v in key.rgba), hacksaw.clamp(key.time)) for key in keys]
        if stops:
            self.use_stops(sorted(stops, key=lambda stop: stop[1]))

    def tree_menu(self, position):
        item = self.tree.itemAt(position)
        if not self.document or item is None:
            return
        kind, target = self.row_of(item)
        menu = QMenu()
        props = []
        if kind == 'emitter':
            for slot, slot_props in target.colors.items():
                for number, prop in enumerate(slot_props):
                    name = hacksaw.SLOT_NAMES[slot] + (f' {number + 1}' if number else '')
                    props.append((name, prop))
        elif kind == 'param':
            props.append((target.name, target.prop))
        if props:
            edit = menu.addMenu('✏️ Edit colors')
            use = menu.addMenu('🎨 Use as palette')
            for name, prop in props:
                edit.addAction(name, lambda name=name, prop=prop: self.edit_prop(name, prop))
                use.addAction(name, lambda prop=prop: self.use_as_palette(prop))
        menu.addAction('Check only this', lambda: self.check_only(item))
        emitters = self.checked('emitter')
        if emitters:
            menu.addSeparator()
            self.blend_menu(menu.addMenu(f'Blend mode of {len(emitters)} checked'), emitters)
            menu.addAction(f'Enable {len(emitters)} checked', lambda: self.enable(emitters, True))
            menu.addAction(f'Disable {len(emitters)} checked', lambda: self.enable(emitters, False))
        menu.exec(self.tree.viewport().mapToGlobal(position))

    def check_only(self, item):
        self.select_none()
        item.setCheckState(0, Qt.CheckState.Checked)

    def enable(self, emitters, enabled):
        self.document.set_enabled(emitters, enabled)
        self.after_edit()

    # ---------------------------------------------------------------- textures

    def show_assets(self, item):
        self.asset_list.clear()
        self.show_preview(-1)
        if item is None or not self.document:
            return
        kind, target = self.row_of(item)
        if kind == 'system':
            owners = target.emitters
        elif kind == 'param':
            owners = [self.row_of(item.parent())[1]]
        else:
            owners = [target]
        resolver = self.document.resolver
        seen = set()
        for owner in owners:
            for asset in owner.assets():
                name = resolver.name_of(asset)
                if (asset.label, name.lower()) in seen:
                    continue
                seen.add((asset.label, name.lower()))
                path = resolver.file_of(asset)
                short = os.path.basename(name) or name
                if asset.is_hash and name == asset.value:
                    short = f'unknown file {name}'
                self.asset_list.addItem(f'{asset.label}: {short}')
                row = self.asset_list.item(self.asset_list.count() - 1)
                row.setData(Qt.ItemDataRole.UserRole, path or '')
                row.setData(Qt.ItemDataRole.UserRole + 1, name)
                row.setToolTip(f'{name}\n' + (path or 'Not in this mod folder')
                               + '\n(double click to copy the path)')
        if self.asset_list.count():
            self.asset_list.setCurrentRow(0)

    def show_preview(self, row):
        self.preview.clear()
        self.preview_info.setText('')
        item = self.asset_list.item(row) if row >= 0 else None
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            self.preview_info.setText('Not in this mod folder')
            return
        if not path.lower().endswith(hacksaw.TEXTURE_EXTENSIONS) and \
                not item.text().lower().endswith(hacksaw.TEXTURE_EXTENSIONS):
            return
        try:
            image, info = load_preview(path)
        except Exception as error:
            self.preview_info.setText(f'No preview: {error}')
            return
        size = self.preview.size().boundedTo(QSize(256, 256)).expandedTo(QSize(64, 64))
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
            size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self.preview_info.setText(info)

    def copy_asset(self, item):
        helper_clipboard(item.data(Qt.ItemDataRole.UserRole + 1))
        self.message('Path copied.')

    # ---------------------------------------------------------------- edits

    def update_buttons(self):
        document = self.document if not self.loading else None
        dirty = bool(document and document.dirty)
        self.save_button.setEnabled(dirty)
        self.save_button.setText('💾 Save *' if dirty else '💾 Save')
        self.undo_button.setEnabled(bool(document and document.history.undo_steps))
        self.redo_button.setEnabled(bool(document and document.history.redo_steps))
        self.old_button.setEnabled(bool(document))
        self.recolor_button.setEnabled(bool(document))
        self.tree.setEnabled(not self.loading)

    def after_edit(self):
        self.tree.viewport().update()
        self.update_buttons()

    def recolor(self):
        if not self.document or self.loading:
            return
        emitters = self.checked('emitter')
        params = self.checked('param')
        if not emitters and not params:
            self.message('Check the emitters to recolor first (or press Select All).')
            return
        slots = [slot for slot, box in self.slot_boxes.items() if box.isChecked()]
        props = [prop for emitter in emitters for slot in slots
                 for prop in emitter.colors.get(slot, ())]
        props += [param.prop for param in params]
        settings = hacksaw.Settings(
            mode=self.mode_box.currentData(),
            palette=self.palette,
            ignore_black_white=self.ignore_box.isChecked(),
            hue=self.hue_slider.value(),
            saturation=self.saturation_slider.value(),
            lightness=self.lightness_slider.value(),
            target_hue=self.target_hue_slider.value(),
            filter_colors=self.filter_colors if self.filter_box.isChecked() else (),
            tolerance=self.tolerance_slider.value(),
        )
        try:
            changed = self.document.recolor(props, settings)
        except Exception as error:
            self.report('Recolor failed, nothing was changed', error)
            return
        self.store_state()
        self.after_edit()
        self.show_assets(self.tree.currentItem())
        self.message(f'Recolored {changed} of {len(props)} colour properties.')

    def undo(self):
        if self.document and not self.loading and self.document.undo():
            self.after_edit()

    def redo(self):
        if self.document and not self.loading and self.document.redo():
            self.after_edit()

    def copy_from_old(self):
        if not self.document:
            return
        path, _ = QFileDialog.getOpenFileName(
            self.widget, 'Older BIN to take the colours from',
            os.path.dirname(self.document.path), 'BIN (*.bin)')
        if not path:
            return
        try:
            copied, matched = self.document.copy_colors(path)
        except Exception as error:
            self.report('Could not copy the colours', error)
            return
        self.after_edit()
        self.message(f'Copied {copied} colour properties from {matched} matching emitters.')

    def save(self):
        """True when the changes were written to the BIN."""
        document = self.document
        if not document or self.loading or not document.dirty:
            return False
        if document.changed_on_disk() and not self.confirm(
                'This BIN was changed by something else since it was opened.\nOverwrite it?'):
            return False
        try:
            document.save(backup=self.backup_box.isChecked())
        except Exception as error:
            self.report('Could not save', error)
            return False
        self.store_state()
        self.update_buttons()
        self.message(f'Saved {os.path.basename(document.path)}.')
        return True


def helper_clipboard(text):
    from PySide6.QtWidgets import QApplication
    QApplication.clipboard().setText(text)


def build(widget):
    widget.hacksaw_page = HacksawPage(widget)
