"""The mandown tab: pick a League patch and download its files (../mandown.py).

The layout follows the mandown tool of LtMAO-pan. The file list is one model
for the whole tree (no widget per file), so a full game opens at once.
"""
import os
import re
import time
from collections import deque

from PySide6.QtCore import (
    QAbstractItemModel, QEvent, QModelIndex, QObject, QPersistentModelIndex, Qt,
    QTimer, Signal,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QToolButton, QVBoxLayout, QWidget,
)

from . import helper
from .control import _ExpandableGroupHoverDelegate, _ExpandableGroupHoverTreeView
from .. import mandown, setting

_LOCALE = re.compile(r'[a-z]{2}_[A-Z]{2}')


class _Node:
    __slots__ = ('name', 'file', 'parent', 'row', 'children', 'shown',
                 'count', 'size', 'checked', 'checked_size')

    def __init__(self, name, parent, file=None):
        self.name = name
        self.parent = parent
        self.file = file
        self.row = 0
        self.children = None if file else []      # all of them
        self.shown = None if file else []         # those the filter lets through
        self.count = 1 if file else 0             # shown files in here
        self.size = file.size if file else 0
        self.checked = 0
        self.checked_size = 0


class _FileTreeModel(QAbstractItemModel):
    """The files of a manifest as folders, optionally filtered.

    While a filter is on, folders count and tick only the files it shows.
    """
    checkedChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root = _Node('', None)
        self.leaves = []
        self.matches = None    # matches(file) of the filter; None shows all

    def set_files(self, files):
        self.beginResetModel()
        self.root = root = _Node('', None)
        self.leaves = []
        folders = {'': root}

        def folder(path):
            node = folders.get(path)
            if node is None:
                above, _, name = path.rpartition('/')
                parent = folder(above)
                node = folders[path] = _Node(name, parent)
                parent.children.append(node)
            return node

        for file in files:
            above, _, name = file.path.rpartition('/')
            parent = folder(above)
            leaf = _Node(name, parent, file)
            parent.children.append(leaf)
            self.leaves.append(leaf)

        for node in folders.values():
            node.children.sort(key=lambda child: (child.file is not None, child.name.lower()))
        self._apply_filter()
        self.endResetModel()
        self.checkedChanged.emit()

    def set_filter(self, matches):
        self.beginResetModel()
        self.matches = matches
        self._apply_filter()
        self.endResetModel()
        self.checkedChanged.emit()

    def _apply_filter(self):
        def visit(node):
            node.shown = []
            for child in node.children:
                if child.file is None:
                    visit(child)
                    visible = bool(child.shown)
                else:
                    visible = self.matches is None or self.matches(child.file)
                if visible:
                    child.row = len(node.shown)
                    node.shown.append(child)

        visit(self.root)
        self._sum(self.root)

    def _sum(self, node):
        node.count = node.size = node.checked = node.checked_size = 0
        for child in node.shown:
            if child.file is None:
                self._sum(child)
            node.count += child.count
            node.size += child.size
            node.checked += child.checked
            node.checked_size += child.checked_size

    def mark(self, checked, wanted=None, under=None):
        """(Un)check the shown files under a node for which wanted(file) is true."""
        def visit(node):
            if node.file is None:
                for child in node.shown:
                    visit(child)
            elif wanted is None or wanted(node.file):
                node.checked = int(checked)
                node.checked_size = node.size if checked else 0

        visit(under or self.root)
        self._sum(self.root)
        self.checkedChanged.emit()

    def clear(self):
        """Uncheck everything, also what the filter hides."""
        for leaf in self.leaves:
            leaf.checked = leaf.checked_size = 0
        self._sum(self.root)
        self.checkedChanged.emit()

    def checked_files(self):
        return [leaf.file for leaf in self.leaves if leaf.checked]

    # Qt model interface
    def _node(self, index):
        return index.internalPointer() if index.isValid() else self.root

    def index(self, row, column, parent=QModelIndex()):
        children = self._node(parent).shown
        if column or not children or not 0 <= row < len(children):
            return QModelIndex()
        return self.createIndex(row, 0, children[row])

    def parent(self, index=QModelIndex()):
        if not index.isValid():
            return QModelIndex()
        node = index.internalPointer().parent
        if node is None or node is self.root:
            return QModelIndex()
        return self.createIndex(node.row, 0, node)

    def rowCount(self, parent=QModelIndex()):
        children = self._node(parent).shown
        return len(children) if children else 0

    def columnCount(self, parent=QModelIndex()):
        return 1

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        if role == Qt.ItemDataRole.DisplayRole:
            icon = '📁' if node.file is None else '📄'
            return f'{icon} {node.name}   ({mandown.human_size(node.size)})'
        if role == Qt.ItemDataRole.CheckStateRole:
            if not node.checked:
                return Qt.CheckState.Unchecked
            if node.checked == node.count:
                return Qt.CheckState.Checked
            return Qt.CheckState.PartiallyChecked
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole or not index.isValid():
            return False
        self.mark(Qt.CheckState(value) != Qt.CheckState.Unchecked,
                  under=index.internalPointer())
        return True


class _Delegate(_ExpandableGroupHoverDelegate):
    _pressed = QPersistentModelIndex()

    def editorEvent(self, event, model, option, index):
        # A click anywhere on a row ticks it (not only on the box), like winLT.
        kind = event.type()
        if (kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                     QEvent.Type.MouseButtonDblClick)
                and event.button() == Qt.MouseButton.LeftButton):
            if kind != QEvent.Type.MouseButtonRelease:
                self._pressed = QPersistentModelIndex(index)
            elif self._pressed == index and option.rect.contains(event.position().toPoint()):
                self._pressed = QPersistentModelIndex()
                role = Qt.ItemDataRole.CheckStateRole
                checked = index.data(role) == Qt.CheckState.Checked
                model.setData(
                    index, Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked, role)
            return True
        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index):
        # Grey folder rows draw their checkbox with the tree's style as well.
        self._base_style = option.widget.style()
        super().paint(painter, option, index)


class _Bridge(QObject):
    """Carries results from the worker threads to the GUI thread."""
    synced = Signal()
    parsed = Signal(object)
    parse_done = Signal()
    download_done = Signal()


def build(widget: QWidget):
    layout = QVBoxLayout()
    bridge = _Bridge(widget)
    state = {'patches': None, 'manifest': None, 'progress': None, 'filter': []}

    def button(text, row, command, width=0):
        tool_button = QToolButton()
        tool_button.setText(text)
        if width:
            tool_button.setMinimumWidth(width)
        tool_button.clicked.connect(lambda _checked=False: command())
        row.addWidget(tool_button)
        return tool_button

    # region, patch, parse
    row = QHBoxLayout()
    row.setSpacing(30)
    layout.addLayout(row)
    row.addWidget(QLabel('🌍 Region:'))
    region_combobox = QComboBox()
    region_combobox.setMinimumWidth(100)
    row.addWidget(region_combobox)
    row.addWidget(QLabel('🧩 Patch:'))
    patch_combobox = QComboBox()
    patch_combobox.setMinimumWidth(300)
    # A scrolling list with a scrollbar: there are hundreds of patches.
    patch_combobox.setStyleSheet('QComboBox { combobox-popup: 0; }')
    patch_combobox.setMaxVisibleItems(20)
    row.addWidget(patch_combobox)
    parse_button = button('🧐 Parse', row, lambda: parse(), 130)
    row.addStretch()

    # selecting
    model = _FileTreeModel(widget)
    row = QHBoxLayout()
    layout.addLayout(row)
    button('🟩 Select all', row, lambda: model.mark(True))
    button('🟥 Deselect all', row, lambda: model.clear())
    button('🟦 Select langs', row, lambda: model.mark(True, is_localized))
    button('🟨 Deselect langs', row, lambda: model.mark(False, is_localized))
    filter_line = QLineEdit()
    filter_line.setPlaceholderText('🔎 Filter (name or language, like rengar or en_US)')
    filter_line.setClearButtonEnabled(True)
    # Its ✕ is a button too: keep LtMAO's button frame off it, so it sits centred.
    filter_line.setStyleSheet(
        'QToolButton { background: transparent; border: none; padding: 0; margin: 0;'
        ' min-height: 0; max-height: 18px; }')
    row.addWidget(filter_line, stretch=1)

    def is_localized(file):
        return any(_LOCALE.fullmatch(flag) for flag in file.flags)

    # Typing hides the files that do not match; what is checked stays checked.
    filter_timer = QTimer(widget)    # waits for a pause in the typing
    filter_timer.setSingleShot(True)
    filter_timer.setInterval(200)

    def apply_filter():
        filter_timer.stop()
        words = filter_line.text().replace('\\', '/').lower().split()
        if words == state['filter']:
            return
        state['filter'] = words

        def matches(file):
            path = file.path.lower()
            flags = [flag.lower() for flag in file.flags]
            return any(word in path or word in flags for word in words)

        model.set_filter(matches if words else None)
        treeview.expandAll()

    filter_timer.timeout.connect(apply_filter)
    filter_line.textChanged.connect(lambda _text: filter_timer.start())
    filter_line.returnPressed.connect(apply_filter)

    # files
    treeview = _ExpandableGroupHoverTreeView()
    treeview.setHeaderHidden(True)
    treeview.setUniformRowHeights(True)    # keeps large trees fast
    treeview.setModel(model)
    treeview.setItemDelegate(_Delegate(treeview))
    # Clicking ticks rows: no selection left behind, and two quick clicks on a
    # folder must not also open or close it (the arrow does that).
    treeview.setSelectionMode(treeview.SelectionMode.NoSelection)
    treeview.setExpandsOnDoubleClick(False)
    # The same checkboxes as the rest of LtMAO.
    treeview.setStyleSheet(
        'QTreeView::indicator { width: 14px; height: 14px; }'
        'QTreeView::indicator:checked { image: url(./res/ui/checkbox-checked.svg); }')
    layout.addWidget(treeview, stretch=1)
    QShortcut(QKeySequence('/'), treeview).activated.connect(treeview.collapseAll)
    QShortcut(QKeySequence('*'), treeview).activated.connect(treeview.expandAll)

    progress_bar = QProgressBar()
    progress_bar.setRange(0, 1000)
    progress_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
    progress_bar.setVisible(False)
    layout.addWidget(progress_bar)

    # cache, download
    row = QHBoxLayout()
    layout.addLayout(row)
    cache_label = QLabel()
    row.addWidget(cache_label)

    def show_cache_size():
        cache_label.setText(f'Cache: {mandown.human_size(mandown.cache_size())}')

    def open_cache():
        os.makedirs(mandown.cache_dir, exist_ok=True)
        os.startfile(os.path.abspath(mandown.cache_dir))

    def clear_cache():
        mandown.clear_cache()
        show_cache_size()

    button('📁 Open', row, open_cache, 200)
    button('❌ Clear', row, clear_cache, 200)
    row.addStretch()
    selection_label = QLabel()
    row.addWidget(selection_label)
    download_button = button('📥 Download selected', row, lambda: download(), 200)
    show_cache_size()

    def show_selection():
        files = model.checked_files()
        text = ''
        if files:
            text = (f'{len(files)} file{"s" if len(files) > 1 else ""}, '
                    f'{mandown.human_size(sum(file.size for file in files))}')
            hidden = len(files) - model.root.checked
            if hidden:    # they are downloaded too, so say so
                text += f' ({hidden} hidden by the filter)'
        selection_label.setText(text)
        treeview.viewport().update()

    model.checkedChanged.connect(show_selection)

    # patch list
    def sync():
        region_combobox.setPlaceholderText('Loading...')

        def work():
            try:
                state['patches'] = mandown.sync_patches()
            except Exception as error:
                print(f'mandown: Error: Could not get the patch list: {error}')

        helper.SafeThread.start('mandown_sync', work, on_finished=bridge.synced.emit)

    def show_regions():
        region_combobox.setPlaceholderText('')
        if not state['patches']:
            return
        saved = setting.get('mandown.region', 'EUW1')
        region_combobox.blockSignals(True)
        region_combobox.clear()
        region_combobox.addItems(list(state['patches']['regions']))
        region_combobox.setCurrentIndex(max(region_combobox.findText(saved), 0))
        region_combobox.blockSignals(False)
        show_patches()

    def show_patches():
        patch_combobox.clear()
        patch_combobox.addItems(
            state['patches']['regions'].get(region_combobox.currentText(), []))

    def region_picked(_index):
        setting.set('mandown.region', region_combobox.currentText())
        setting.save()
        show_patches()

    bridge.synced.connect(show_regions)
    region_combobox.currentIndexChanged.connect(show_patches)
    region_combobox.activated.connect(region_picked)

    # parse
    def parse():
        if not state['patches']:
            sync()    # it failed before
            return
        commit = state['patches']['commit']
        region, patch = region_combobox.currentText(), patch_combobox.currentText()
        if not region or not patch:
            return

        def work():
            try:
                print(f'mandown: Start: Parse {region} {patch}.')
                manifest = mandown.load_manifest(commit, region, patch)
                print(f'mandown: Finish: Parse {region} {patch}: {len(manifest.files)} files.')
                bridge.parsed.emit(manifest)
            except Exception as error:
                print(f'mandown: Error: Parse {region} {patch}: {error}')

        if helper.SafeThread.start('mandown_parse', work, on_finished=bridge.parse_done.emit):
            parse_button.setEnabled(False)

    def show_files(manifest):
        state['manifest'] = manifest
        model.set_files(manifest.files)
        treeview.expandAll()
        show_cache_size()

    bridge.parsed.connect(show_files)
    bridge.parse_done.connect(lambda: parse_button.setEnabled(True))

    # download
    samples = deque()    # (time, bytes done) of the last seconds, for the speed
    timer = QTimer(widget)
    timer.setInterval(250)

    def show_progress():
        progress = state['progress']
        if progress is None:
            return
        done, total, phase = progress.done, progress.total, progress.phase
        progress_bar.setValue(min(1000, done * 1000 // total) if total else 0)
        text = f'{phase}: {mandown.human_size(done)} / {mandown.human_size(total)}' if total else phase
        if phase == 'Downloading':
            now = time.monotonic()
            samples.append((now, done))
            while now - samples[0][0] > 8:
                samples.popleft()
            seconds, received = now - samples[0][0], done - samples[0][1]
            if seconds >= 1 and received > 0:
                speed = received / seconds
                left = int((total - done) / speed)
                text += (f'   {mandown.human_size(speed)}/s   '
                         f'{left // 3600}:{left // 60 % 60:02}:{left % 60:02} left')
        progress_bar.setFormat(text)

    timer.timeout.connect(show_progress)

    def download():
        if state['progress'] is not None:    # the button reads Cancel
            state['progress'].cancel.set()
            return
        manifest, files = state['manifest'], model.checked_files()
        if not files:
            print('mandown: Error: Parse a patch and check the files to download first.')
            return
        output_dir = QFileDialog.getExistingDirectory(
            widget, 'Select Output Folder', setting.get('qtGUI.default_folder', ''))
        if not output_dir:
            return
        progress = mandown.Progress()

        def work():
            try:
                mandown.download(manifest, files, output_dir, progress)
            except mandown.Cancelled:
                print('mandown: Cancelled. Download the same files to the same folder to continue.')
            except Exception as error:
                print(f'mandown: Error: Download: {error}')

        if helper.SafeThread.start('mandown', work, on_finished=bridge.download_done.emit):
            state['progress'] = progress
            samples.clear()
            progress_bar.setValue(0)
            progress_bar.setFormat('')
            progress_bar.setVisible(True)
            download_button.setText('⛔ Cancel')
            timer.start()

    def download_finished():
        timer.stop()
        state['progress'] = None
        progress_bar.setVisible(False)
        download_button.setText('📥 Download selected')

    bridge.download_done.connect(download_finished)

    widget.setLayout(layout)
    sync()
