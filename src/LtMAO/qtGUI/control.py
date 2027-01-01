from PySide6.QtWidgets import (
    QWidget, 
    QLabel,
    QToolButton,
    QPlainTextEdit,
    QVBoxLayout,
    QHBoxLayout,
    QFileDialog,
    QCheckBox,
    QLineEdit,
    QScrollArea,
    QTabWidget,
    QComboBox,
    QGridLayout,
    QTableWidget,
    QTableWidgetItem,
    QItemDelegate,
    QTextEdit,
    QTreeView,
    QSlider, 
    QTreeWidget,
    QTreeWidgetItem,
    QListWidget,
    QListWidgetItem,
    QListView,
    QStyledItemDelegate,
    QStyle,
    QStyleOptionViewItem,
    QApplication,
    QSplitter,
    QAbstractItemView,
    QMessageBox,
    QSizePolicy,
    QToolTip,
)
from PySide6.QtGui import QStandardItem, QStandardItemModel, QShortcut, QKeySequence, QBrush, QColor, QPainter, QCursor, QPen, QPalette
from PySide6.QtCore import Qt, QObject, Signal, Slot, QTimer, QItemSelectionModel, QAbstractItemModel, QAbstractListModel, QModelIndex, QPersistentModelIndex, QEvent, QPoint, QRect, QRectF, QSize


import os, os.path
import time
import threading
from threading import Thread

from . import helper
from .. import launch_prewarm
from .. import (
    setting,
    lepath,
)

qtwidgets = None


class _MaskViewerPreloadBridge(QObject):
    """Deliver Mask Viewer preload stages to the Qt thread."""
    parsed = Signal(int, object, object)
    completed = Signal(int, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parsed_callback = None
        self.completed_callback = None
        self.parsed.connect(
            self._dispatch_parsed, Qt.ConnectionType.QueuedConnection
        )
        self.completed.connect(
            self._dispatch_completed, Qt.ConnectionType.QueuedConnection
        )

    @Slot(int, object, object)
    def _dispatch_parsed(self, generation, result, error):
        if self.parsed_callback is not None:
            self.parsed_callback(generation, result, error)

    @Slot(int, object, object)
    def _dispatch_completed(self, generation, result, error):
        if self.completed_callback is not None:
            self.completed_callback(generation, result, error)


class _BumpathWorkerClient(QObject):
    """Small asynchronous RPC client for one persistent Bumpath process."""

    completed = Signal(int, object)
    log_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        from ..bumpath_worker import _worker_main

        import multiprocessing

        self._context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = self._context.Pipe(duplex=True)
        self._connection = parent_connection
        self._process = self._context.Process(
            target=_worker_main,
            args=(child_connection,),
            name="LtMAO-Bumpath",
            daemon=True,
        )
        self._process.start()
        child_connection.close()

        self._next_id = 0
        self._callbacks = {}
        self._queue = []
        self._current_id = None
        self._stopping = threading.Event()

        self.completed.connect(
            self._dispatch, Qt.ConnectionType.QueuedConnection
        )
        self.log_message.connect(
            self._write_log, Qt.ConnectionType.QueuedConnection
        )

        self._reader_thread = threading.Thread(
            target=self._read_messages,
            name="ltmao-bumpath-ipc",
            daemon=True,
        )
        self._reader_thread.start()

    @Slot(str)
    def _write_log(self, message):
        if message:
            print(message)

    def request(self, command, payload, callback):
        """Queue a command; its callback always runs on the Qt thread."""
        self._next_id += 1
        request_id = self._next_id
        self._callbacks[request_id] = callback
        self._queue.append((request_id, command, payload or {}))
        self._send_next()
        return request_id

    def _send_next(self):
        if (
            self._current_id is not None
            or not self._queue
            or self._stopping.is_set()
        ):
            return

        request_id, command, payload = self._queue.pop(0)
        if not self._process.is_alive():
            callback = self._callbacks.pop(request_id, None)
            if callback is not None:
                callback({
                    "ok": False,
                    "error": "The Bumpath worker process is not running.",
                })
            self._send_next()
            return

        self._current_id = request_id
        try:
            self._connection.send({
                "id": request_id,
                "command": command,
                "payload": payload,
            })
        except Exception as error:
            self._current_id = None
            callback = self._callbacks.pop(request_id, None)
            if callback is not None:
                callback({"ok": False, "error": str(error)})
            self._send_next()

    def _read_messages(self):
        while not self._stopping.is_set():
            try:
                message = self._connection.recv()
            except (EOFError, OSError):
                if not self._stopping.is_set():
                    request_id = self._current_id or 0
                    self.completed.emit(request_id, {
                        "ok": False,
                        "error": "The Bumpath worker exited unexpectedly.",
                    })
                return

            kind = message.get("kind")
            if kind == "log":
                self.log_message.emit(message.get("text", ""))
            elif kind == "fatal":
                self.log_message.emit(
                    "bumpath: Worker startup failed: "
                    + message.get("error", "Unknown startup error.")
                )
            elif kind == "result":
                self.completed.emit(
                    message.get("id", 0),
                    message.get("result") or {},
                )

    @Slot(int, object)
    def _dispatch(self, request_id, result):
        if request_id == self._current_id:
            self._current_id = None
        callback = self._callbacks.pop(request_id, None)
        if callback is not None:
            callback(result)
        self._send_next()

    def shutdown(self):
        """Ask the child to exit when the page/application is being destroyed."""
        if self._stopping.is_set():
            return
        try:
            if self._process.is_alive():
                self._connection.send({
                    "id": 0,
                    "command": "shutdown",
                    "payload": {},
                })
        except Exception:
            pass
        self._stopping.set()
        try:
            self._connection.close()
        except Exception:
            pass
        try:
            self._process.join(timeout=0.4)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(timeout=0.4)
        except Exception:
            pass



class _BumpathSkinModel(QAbstractListModel):
    """One selectable row per SkinN, backed by all matching root BINs."""

    checkedChanged = Signal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Rows are (display label, tuple of source BIN keys, checked).
        self._items = []

    def set_entries(self, entries):
        self.beginResetModel()
        self._items = entries if isinstance(entries, list) else list(entries)
        self.endResetModel()

    def checked_keys(self):
        """Flatten selected skins into all of their root BIN keys."""
        selected = []
        for _label, keys, checked in self._items:
            if checked:
                selected.extend(keys)
        return selected

    def checked_count(self):
        return sum(1 for _label, _keys, checked in self._items if checked)

    def set_all_checked(self, checked):
        checked = bool(checked)
        updated = []
        changed = False
        for label, keys, old_checked in self._items:
            if old_checked != checked:
                changed = True
            updated.append((label, keys, checked))
        if not changed:
            return
        self._items = updated
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self.checkedChanged.emit("*", checked)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        label, keys, checked = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return label
        if role == Qt.ItemDataRole.CheckStateRole:
            return (
                Qt.CheckState.Checked if checked
                else Qt.CheckState.Unchecked
            )
        if role == Qt.ItemDataRole.UserRole:
            return keys
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsUserCheckable
        )

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if (
            role != Qt.ItemDataRole.CheckStateRole
            or not index.isValid()
            or not 0 <= index.row() < len(self._items)
        ):
            return False
        label, keys, old_checked = self._items[index.row()]
        try:
            checked = int(value) == int(Qt.CheckState.Checked)
        except (TypeError, ValueError):
            checked = value == Qt.CheckState.Checked
        if checked == old_checked:
            return True
        self._items[index.row()] = (label, keys, checked)
        self.dataChanged.emit(
            index, index, [Qt.ItemDataRole.CheckStateRole]
        )
        self.checkedChanged.emit(label, checked)
        return True


class _BumpathCheckDelegate(QStyledItemDelegate):
    """Make skin checkbox clicks explicit across Qt styles."""

    def editorEvent(self, event, model, option, index):
        event_type = event.type()
        is_mouse_toggle = (
            event_type == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        )
        is_keyboard_toggle = (
            event_type == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select)
        )
        if not (is_mouse_toggle or is_keyboard_toggle):
            return False

        current = model.data(index, Qt.ItemDataRole.CheckStateRole)
        try:
            is_checked = int(current) == int(Qt.CheckState.Checked)
        except (TypeError, ValueError):
            is_checked = current == Qt.CheckState.Checked

        next_state = (
            Qt.CheckState.Unchecked
            if is_checked else Qt.CheckState.Checked
        )
        # The skin model emits checkedChanged and schedules the debounced scan.
        return bool(
            model.setData(index, next_state, Qt.ItemDataRole.CheckStateRole)
        )


class _BumpathTreeModel(QAbstractItemModel):
    """Lazy tree model; no QStandardItem is allocated per BIN reference."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._tree = {}
        self._entries = []
        self._entry_rows = {}
        self._reference_items = {}
        self._visible_reference_indices = {}
        self._missing_only = False
        self._status = None

    def set_tree(self, tree):
        self.beginResetModel()
        self._status = None
        self._tree = tree or {}
        self._reference_items = {}
        self._visible_reference_indices = {}
        self._rebuild_entries()
        self.endResetModel()

    def _rebuild_entries(self):
        # Keep parent rows in sync with the child filter: a parent is useful
        # in missing-only mode only when at least one referenced file is absent.
        from .. import bumpath

        self._entries = bumpath.visible_tree_entry_hashes(
            self._tree, missing_only=self._missing_only
        )
        self._entry_rows = {
            entry_hash: row for row, entry_hash in enumerate(self._entries)
        }

    def set_status(self, message):
        self.beginResetModel()
        self._status = message
        self._tree = {}
        self._entries = []
        self._entry_rows = {}
        self._reference_items = {}
        self._visible_reference_indices = {}
        self.endResetModel()

    def set_missing_only(self, enabled):
        enabled = bool(enabled)
        if enabled == self._missing_only:
            return
        self.beginResetModel()
        self._missing_only = enabled
        self._visible_reference_indices = {}
        self._rebuild_entries()
        self.endResetModel()

    def _references(self, entry_hash):
        items = self._reference_items.get(entry_hash)
        if items is None:
            source = self._tree.get(entry_hash, ())
            if isinstance(source, dict):
                # Backward compatibility with cached pre-compaction trees.
                items = tuple(
                    (existed, path)
                    for _key, (existed, path) in source.items()
                )
            else:
                items = tuple(source)
            self._reference_items[entry_hash] = items
        return items

    def _visible_refs(self, entry_hash):
        if not self._missing_only:
            return range(len(self._references(entry_hash)))
        visible = self._visible_reference_indices.get(entry_hash)
        if visible is None:
            items = self._references(entry_hash)
            visible = tuple(
                index for index, (existed, _path) in enumerate(items)
                if not existed
            )
            self._visible_reference_indices[entry_hash] = visible
        return visible

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            internal_id = parent.internalId()
            if internal_id >> 32:
                return 0
            entry_row = internal_id - 1
            if not 0 <= entry_row < len(self._entries):
                return 0
            return len(self._visible_refs(self._entries[entry_row]))
        if self._status is not None:
            return 1
        return len(self._entries)

    def columnCount(self, parent=QModelIndex()):
        return 1

    def index(self, row, column, parent=QModelIndex()):
        if column != 0 or row < 0:
            return QModelIndex()
        if not parent.isValid():
            if self._status is not None:
                return self.createIndex(0, 0, 0) if row == 0 else QModelIndex()
            if row >= len(self._entries):
                return QModelIndex()
            return self.createIndex(row, 0, row + 1)

        parent_id = parent.internalId()
        if parent_id >> 32:
            return QModelIndex()
        entry_row = parent_id - 1
        if not 0 <= entry_row < len(self._entries):
            return QModelIndex()
        entry_hash = self._entries[entry_row]
        visible = self._visible_refs(entry_hash)
        if row >= len(visible):
            return QModelIndex()
        original_index = visible[row]
        internal_id = ((entry_row + 1) << 32) | (original_index + 1)
        return self.createIndex(row, 0, internal_id)

    def parent(self, index):
        if not index.isValid() or self._status is not None:
            return QModelIndex()
        internal_id = index.internalId()
        entry_encoded = internal_id >> 32
        if not entry_encoded:
            return QModelIndex()
        entry_row = entry_encoded - 1
        if not 0 <= entry_row < len(self._entries):
            return QModelIndex()
        return self.createIndex(entry_row, 0, entry_row + 1)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        if self._status is not None:
            return self._status
        internal_id = index.internalId()
        entry_encoded = internal_id >> 32
        if not entry_encoded:
            entry_row = internal_id - 1
            if not 0 <= entry_row < len(self._entries):
                return None
            entry_hash = self._entries[entry_row]
            entry_name = self.state.entry_name.get(entry_hash, entry_hash)
            prefix = self.state.entry_prefix.get(
                entry_hash, self.state.default_prefix
            )
            return f"🎟️ {entry_hash} 🎫 {entry_name}: 🔗 {prefix}"

        entry_row = entry_encoded - 1
        original_index = (internal_id & 0xFFFFFFFF) - 1
        if not 0 <= entry_row < len(self._entries):
            return None
        entry_hash = self._entries[entry_row]
        refs = self._references(entry_hash)
        if not 0 <= original_index < len(refs):
            return None
        existed, path = refs[original_index]
        return f'{"🟢" if existed else "🔴"} {path}'

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def entry_hash_for_index(self, index):
        if not index.isValid() or self._status is not None:
            return None
        internal_id = index.internalId()
        entry_encoded = internal_id >> 32
        entry_row = entry_encoded - 1 if entry_encoded else internal_id - 1
        if 0 <= entry_row < len(self._entries):
            return self._entries[entry_row]
        return None

    def entry_hash_at(self, row):
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def refresh_entries(self, entry_hashes):
        for entry_hash in entry_hashes:
            row = self._entry_rows.get(entry_hash)
            if row is not None:
                index = self.createIndex(row, 0, row + 1)
                self.dataChanged.emit(
                    index, index, [Qt.ItemDataRole.DisplayRole]
                )


_BNK_WEM_HOVER_ROLE = int(Qt.ItemDataRole.UserRole) + 0x4C4D


class _ExpandableGroupHoverDelegate(QStyledItemDelegate):
    """Give expandable groups and parsed BNK WEM rows a neutral grey hover."""

    # HAI's muted charcoal-grey row highlight.
    _group_hover_background = QBrush(QColor(62, 51, 51))

    def __init__(self, parent=None):
        super().__init__(parent)
        # Use the application's base Fusion style directly. Calling the
        # widget's stylesheet wrapper would reapply QTreeView::item:hover.
        self._base_style = QApplication.style()

    def paint(self, painter, option, index):
        model = index.model()
        if (
            option.state & QStyle.StateFlag.State_MouseOver
            and not option.state & QStyle.StateFlag.State_Selected
            and model is not None
            and (
                model.hasChildren(index)
                or bool(index.data(_BNK_WEM_HOVER_ROLE))
            )
        ):
            group_option = QStyleOptionViewItem(option)
            self.initStyleOption(group_option, index)
            group_option.state &= ~QStyle.StateFlag.State_MouseOver
            group_option.backgroundBrush = self._group_hover_background
            self._base_style.drawControl(
                QStyle.ControlElement.CE_ItemViewItem,
                group_option,
                painter,
                option.widget,
            )
            return

        # Unmarked leaf rows and selected items retain the original pink
        # stylesheet hover/selection behavior.
        super().paint(painter, option, index)


class _ExpandableGroupHoverMixin:
    """Extend grey hover across branch indentation for groups and WEM rows."""

    _group_hover_background = _ExpandableGroupHoverDelegate._group_hover_background

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._last_hovered_index = QPersistentModelIndex()
        self._hovered_grey_item_index = QPersistentModelIndex()
        self._winlt_hovered_checkbox = None
        self._winlt_hovered_item_index = QPersistentModelIndex()
        accent = getattr(
            qtwidgets,
            'accent_brush',
            QBrush(QColor(181, 75, 155)),
        ).color()
        # The old appearance was the pink tree highlight composited with the
        # checkbox's 50%-black background. Precompute that exact opaque tint
        # so WINLT can paint the finished color once instead of layering them.
        self._winlt_hover_background = QColor(
            (accent.red() * 128 + 127) // 255,
            (accent.green() * 128 + 127) // 255,
            (accent.blue() * 128 + 127) // 255,
        )
        self._winlt_normal_background = QColor(0, 0, 0, 127)
        # Mouse tracking is needed to update the single hovered row without
        # waiting for a button press. It does not change item selection.
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def _update_hovered_row(self, index):
        if not index.isValid():
            return
        rect = self.visualRect(index.sibling(index.row(), index.column()))
        rect.setLeft(self.viewport().rect().left())
        rect.setRight(self.viewport().rect().right())
        self.viewport().update(rect)

    def _set_winlt_hovered_checkbox(self, checkbox):
        """Keep the option-row highlight in sync with the hovered item."""
        if self._winlt_hovered_checkbox is checkbox:
            return

        previous_index = self._winlt_hovered_item_index
        self._winlt_hovered_checkbox = checkbox
        self._winlt_hovered_item_index = (
            QPersistentModelIndex(
                self.indexFromItem(checkbox._tree_item, 0)
            )
            if checkbox is not None
            else QPersistentModelIndex()
        )
        # The tree paints both the row fill and outline in one viewport pass.
        # Repaint only the old/new row rectangles and their branch gutters.
        self._update_winlt_row_area(previous_index)
        self._update_winlt_branch_area(previous_index)
        self._update_winlt_row_area(self._winlt_hovered_item_index)
        self._update_winlt_branch_area(self._winlt_hovered_item_index)

    def _update_winlt_row_area(self, index):
        """Repaint one WINLT option row in the tree viewport."""
        if not index.isValid():
            return
        rect = self.visualRect(index)
        if rect.isValid():
            self.viewport().update(rect)

    def _update_winlt_branch_area(self, index):
        """Repaint only the branch gutter for a WINLT option row."""
        if not index.isValid():
            return
        rect = self.visualRect(index)
        branch_right = rect.left() - 1
        rect.setLeft(self.viewport().rect().left())
        rect.setRight(branch_right)
        if rect.isValid():
            self.viewport().update(rect)

    def _sync_winlt_hover_from_position(self, position):
        if self.objectName() != 'winLTContextTree':
            return

        viewport = self.viewport()
        if not viewport.rect().contains(position):
            self._set_winlt_hovered_checkbox(None)
            return

        # Resolve by the row's far edge, not the pointer's x-coordinate.
        # That keeps the same option active while the pointer is over the
        # branch/connector gutter to the left of its embedded checkbox.
        row_position = QPoint(viewport.rect().right(), position.y())
        index = self.indexAt(row_position)
        item = self.itemFromIndex(index) if index.isValid() else None
        checkbox = (
            self.itemWidget(item, 0)
            if item is not None and item.childCount() == 0
            else None
        )
        self._set_winlt_hovered_checkbox(checkbox)

    def _sync_winlt_hover_from_cursor(self):
        position = self.viewport().mapFromGlobal(QCursor.pos())
        self._sync_winlt_hover_from_position(position)

    def viewportEvent(self, event):
        event_type = event.type()

        if event_type == QEvent.Type.MouseMove:
            position = event.position().toPoint()
            self._sync_winlt_hover_from_position(position)
            index = self.indexAt(position)
            hovered = QPersistentModelIndex(index) if index.isValid() else QPersistentModelIndex()

            # The model is queried only when the pointer enters a different
            # item. Repeated mouse-move events within the same row are cheap.
            if hovered != self._last_hovered_index:
                self._last_hovered_index = hovered
                model = self.model()
                group = (
                    hovered
                    if hovered.isValid()
                    and model is not None
                    and (
                        model.hasChildren(index)
                        or bool(index.data(_BNK_WEM_HOVER_ROLE))
                    )
                    else QPersistentModelIndex()
                )
                if group != self._hovered_grey_item_index:
                    previous = self._hovered_grey_item_index
                    self._hovered_grey_item_index = group
                    self._update_hovered_row(previous)
                    self._update_hovered_row(group)

        elif event_type == QEvent.Type.Leave:
            self._last_hovered_index = QPersistentModelIndex()
            if self.objectName() == 'winLTContextTree':
                self._set_winlt_hovered_checkbox(None)
            if self._hovered_grey_item_index.isValid():
                previous = self._hovered_grey_item_index
                self._hovered_grey_item_index = QPersistentModelIndex()
                self._update_hovered_row(previous)

        return super().viewportEvent(event)

    def drawRow(self, painter, option, index):
        super().drawRow(painter, option, index)

        if (
            self.objectName() != 'winLTContextTree'
            or not index.parent().isValid()
        ):
            return

        hovered = (
            self._winlt_hovered_item_index.isValid()
            and self._winlt_hovered_item_index == index
        )
        painter.save()
        painter.fillRect(
            option.rect,
            self._winlt_hover_background
            if hovered else self._winlt_normal_background,
        )
        if hovered:
            # Paint the same one-pixel outline in the same pass as the fill.
            painter.setPen(qtwidgets.accent_brush.color())
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
        painter.restore()

    def drawBranches(self, painter, rect, index):
        winlt_hovered = self._winlt_hovered_item_index
        if (
            self.objectName() == 'winLTContextTree'
            and winlt_hovered.isValid()
            and winlt_hovered == index
        ):
            # Continue the option's single-layer dark-pink highlight through
            # the branch gutter. Native connectors are drawn on top below.
            painter.fillRect(rect, self._winlt_hover_background)

        hovered = self._hovered_grey_item_index
        if (
            hovered.isValid()
            and hovered == index
            and self.selectionModel() is not None
            and not self.selectionModel().isSelected(index)
        ):
            # QTreeView paints the branch background before this call.
            # Repaint only this item's indentation rectangle grey, then let
            # Qt render the native disclosure arrow and branch connectors.
            painter.fillRect(rect, self._group_hover_background)

        super().drawBranches(painter, rect, index)

        # The NXT stylesheet/style combination omits the faint vertical
        # connector that HAI shows beneath expanded winLT groups. Draw the
        # direct-child segment explicitly without changing other tree views.
        if (
            self.objectName() == 'winLTContextTree'
            and index.parent().isValid()
            and not index.parent().parent().isValid()
        ):
            painter.save()
            # HAI's branch connector is a subdued grey, not a bright white line.
            painter.setPen(QColor(112, 106, 106, 150))
            branch_x = rect.left() + max(1, self.indentation() // 2)
            painter.drawLine(branch_x, rect.top(), branch_x, rect.bottom())
            painter.restore()


class _ExpandableGroupHoverTreeView(_ExpandableGroupHoverMixin, QTreeView):
    pass


class _ExpandableGroupHoverTreeWidget(_ExpandableGroupHoverMixin, QTreeWidget):
    pass


class _TroybinListDelegate(QStyledItemDelegate):
    """Troybin rows with a remove button pinned to the visible right edge.

    The button is painted, not a child widget, so long file names can never
    push it out of view and every row stays a plain, cheap list item.
    """

    _SIDE = 20
    _MARGIN = 4

    def __init__(self, view, on_remove):
        super().__init__(view)
        self._view = view
        self._on_remove = on_remove
        view.setMouseTracking(True)
        view.viewport().installEventFilter(self)

    def _button_rect(self, row_rect):
        right = min(row_rect.right(), self._view.viewport().width() - 1)
        return QRect(
            right - self._SIDE - self._MARGIN + 1,
            row_rect.top() + (row_rect.height() - self._SIDE) // 2,
            self._SIDE, self._SIDE,
        )

    def sizeHint(self, option, index):
        # Width stays minimal: names are elided to whatever the list offers.
        height = super().sizeHint(option, index).height()
        return QSize(0, max(height, self._SIDE + 2 * self._MARGIN))

    def paint(self, painter, option, index):
        item_option = QStyleOptionViewItem(option)
        self.initStyleOption(item_option, index)
        text, item_option.text = item_option.text, ''
        widget = option.widget
        widget.style().drawControl(
            QStyle.ControlElement.CE_ItemViewItem, item_option, painter, widget
        )

        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        button = self._button_rect(option.rect)
        text_rect = option.rect.adjusted(8, 0, -6, 0)
        if hovered:
            text_rect.setRight(button.left() - 6)

        painter.save()
        painter.setFont(item_option.font)
        painter.setPen(item_option.palette.color(
            QPalette.ColorRole.HighlightedText if selected or hovered
            else QPalette.ColorRole.Text
        ))
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            item_option.fontMetrics.elidedText(
                text, Qt.TextElideMode.ElideMiddle, text_rect.width()
            ),
        )
        if hovered:
            pointed = button.contains(
                self._view.viewport().mapFromGlobal(QCursor.pos())
            )
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 230 if pointed else 130))
            painter.drawRoundedRect(QRectF(button), 3, 3)
            # Drawn as two strokes: a font's "x" glyph is not centred in its
            # line box, which made the old button look shifted downwards.
            painter.setPen(QPen(QColor(255, 255, 255), 1.6))
            cross = QRectF(button).adjusted(6, 6, -6, -6)
            painter.drawLine(cross.topLeft(), cross.bottomRight())
            painter.drawLine(cross.topRight(), cross.bottomLeft())
        painter.restore()

    def eventFilter(self, watched, event):
        viewport = self._view.viewport()
        if watched is not viewport:
            return super().eventFilter(watched, event)
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            viewport.update()
            return False
        if kind not in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
            QEvent.Type.ToolTip,
        ):
            return False
        position = (
            event.pos() if kind == QEvent.Type.ToolTip
            else event.position().toPoint()
        )
        index = self._view.indexAt(position)
        if not index.isValid() or not self._button_rect(
            self._view.visualRect(index)
        ).contains(position):
            return False
        if kind == QEvent.Type.ToolTip:
            QToolTip.showText(event.globalPos(), 'Remove this Troybin', viewport)
            return True
        # Consumed here so removing a row never also changes the selection.
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_remove(index.data(Qt.ItemDataRole.UserRole))
        return True


class _TroygradeBridge(QObject):
    preview_ready = Signal(str, str, str)
    preview_failed = Signal(str, str, str)
    preview_done = Signal()
    extract_ready = Signal(str, str)
    extract_failed = Signal(str, str)
    extract_done = Signal(int, int)


class Control: 
    def __init__(self, name, page_id, build_command):
        self.name = name
        self.page_id = page_id
        self.widget: QToolButton = None
        self.content: QWidget = None
        self.container: QWidget = None
        self.build_command = build_command
        self.built = False
        
def on_page_id_changed(event, page_id):
    # Old settings can still point to pages removed from this version.
    if not any(c.page_id == page_id for c in all):
        page_id = all[0].page_id if all else 100

    for c in all:
        page_container = c.container or c.content
        if c.page_id == page_id:
            # Construct each tool page only once, then show its stable container.
            if not c.built:
                c.build_command(c.content)
                c.built = True
            page_container.setVisible(True)
            if c.page_id == 100:
                c.widget.setStyleSheet(f'background-color: {qtwidgets.accent_color};')
            else:
                c.widget.setChecked(True)
        else:
            page_container.setVisible(False)
            if c.page_id == 100:
                c.widget.setStyleSheet(f'QStatusBar {{ background-color: rgba(0, 0, 0, 127) }} QStatusBar:hover {{ background-color: {qtwidgets.accent_color}; }}')
            else:
                c.widget.setChecked(False)

    stored_page_id = setting.get('qtGUI.page_id', None)
    default_page_id = all[0].page_id if all else 100
    # Do not create pref/settings.json merely to persist the default page.
    # Non-default selections and corrections to stored values are persisted.
    if stored_page_id != page_id and (
        stored_page_id is not None or page_id != default_page_id
    ):
        setting.set('qtGUI.page_id', page_id)
        setting.save()

# --- background preparation -------------------------------------------------
# Opening a tool page for the first time used to import its modules (audio DLLs,
# parsers...) and build and style its widgets in one go on the GUI thread, which
# showed up as a short freeze. After the window is up we import those modules
# on a worker thread and build the pages one at a time on idle ticks, so a first
# click only has to show an already finished page.
PREWARM_MODULES = tuple(dict.fromkeys(
    name
    for page_id in (10, 11, 13, 1, 2, 3, 14, 5, 6, 7, 9, 12)
    for name in launch_prewarm.modules_for(page_id)
))
# Keep pages with heavyweight or external-tool setup lazy. winLT's page
# construction only creates controls; Registry/COM work stays behind its buttons.
# mandown (15) asks GitHub for the patch list when it is built.
NO_PREBUILD_PAGE_IDS = (8, 5, 15)
# Opened first, since they were the ones that stuttered.
PREBUILD_FIRST_PAGE_IDS = (10, 11, 13)
PREBUILD_START_DELAY_MS = 900
PREBUILD_STEP_DELAY_MS = 120


def _prewarm_imports(names=PREWARM_MODULES):
    from importlib import import_module
    for name in names:
        try:
            import_module(f'{__package__.rsplit(".", 1)[0]}.{name}')
        except Exception as error:
            print(f'qtGUI: Prewarm skipped {name}: {error}')


def _prebuild_order():
    controls_by_id = {c.page_id: c for c in all}
    first = [
        controls_by_id[page_id]
        for page_id in PREBUILD_FIRST_PAGE_IDS
        if page_id in controls_by_id
    ]
    rest = [
        c for c in all
        if c.page_id not in PREBUILD_FIRST_PAGE_IDS
        and c.page_id not in NO_PREBUILD_PAGE_IDS
        and c.page_id != 100
    ]
    return [c for c in first + rest if not c.built]


def prebuild_page(c):
    """Build and style a hidden page now. Returns True when it is ready."""
    if c.built:
        return True
    try:
        c.build_command(c.content)
        for child in c.content.findChildren(QWidget):
            child.ensurePolished()
    except Exception as error:
        # Leave it unbuilt: opening the page builds it again and reports normally.
        print(f'qtGUI: Prebuild skipped {c.name.splitlines()[-1]}: {error}')
        # Undo the half-built page so a later build starts from a clean widget.
        layout = c.content.layout()
        if layout is not None:
            QWidget().setLayout(layout)
        for child in c.content.findChildren(QWidget):
            child.deleteLater()
        return False
    c.built = True
    return True


def start_background_prepare(delay_ms=PREBUILD_START_DELAY_MS):
    """Call once after the main window is shown."""
    import threading
    state = {
        'queue': None,
        'winlt_imports_done': False,
        'winlt_prebuild_done': False,
        'imports_done': False,
    }

    def step():
        # Build winLT as soon as its own imports are ready. The remaining tool
        # imports continue in parallel, without holding up this page.
        if not state['winlt_prebuild_done']:
            if not state['winlt_imports_done']:
                QTimer.singleShot(PREBUILD_STEP_DELAY_MS, step)
                return

            winlt_page = next(
                (c for c in all if c.page_id == 13), None
            )
            if winlt_page is not None and not winlt_page.built:
                prebuild_page(winlt_page)
            state['winlt_prebuild_done'] = True

        if not state['imports_done']:
            QTimer.singleShot(PREBUILD_STEP_DELAY_MS, step)
            return
        if state['queue'] is None:
            state['queue'] = _prebuild_order()
        while state['queue']:
            c = state['queue'].pop(0)
            if c.built:
                continue
            prebuild_page(c)
            break
        if state['queue']:
            QTimer.singleShot(PREBUILD_STEP_DELAY_MS, step)

    def imports_worker():
        winlt_modules = launch_prewarm.modules_for(13)
        _prewarm_imports(winlt_modules)
        state['winlt_imports_done'] = True

        winlt_modules = set(winlt_modules)
        remaining_modules = tuple(
            name for name in PREWARM_MODULES if name not in winlt_modules
        )
        _prewarm_imports(remaining_modules)
        state['imports_done'] = True

    def begin():
        threading.Thread(
            target=imports_worker, name='ltmao-prewarm', daemon=True
        ).start()
        step()

    QTimer.singleShot(delay_ms, begin)


all = [
    Control('📖\nhash_helper', 1, lambda widget: build_hash_helper(widget)),
    Control('🎬\nmask_viewer', 2, lambda widget: build_mask_viewer(widget)),
    Control('🐱\nhapiBin', 3, lambda widget: build_hapiBin(widget)),
    Control('🎨\nhacksaw', 14, lambda widget: build_hacksaw(widget)),
    Control('🍑\nbumpath', 5, lambda widget: build_bumpath(widget)),
    Control('📦\nwad_tool', 6, lambda widget: build_wad_tool(widget)),
    Control('🛠️\nsborf', 7, lambda widget: build_sborf(widget)),
    Control('🍋\nlemon3d', 8, lambda widget: build_lemon3d(widget)),
    Control('🛣️\ntexsmart', 9, lambda widget: build_texsmart(widget)),
    Control('🧭\ntroygrade', 12, lambda widget: build_troygrade(widget)),
    Control('🔊\nbnk_tool', 10, lambda widget: build_bnk_tool(widget)),
    Control('📼\nwiwawe', 11, lambda widget: build_wiwawe(widget)),
    Control('🌐\nmandown', 15, lambda widget: build_mandown(widget)),
    Control('🪟\nwinLT', 13, lambda widget: build_winLT(widget)),
]

def build_hash_helper(widget: QWidget):
    from .. import hash_helper, pyRitoFile
    hash_helper.init(create_dirs=False)

    layout = QVBoxLayout()

    # path hash + reset button
    def get_hash_path(hash_id):
        if hash_id == 0:
            return setting.get('CDTBHashes.local_dir', hash_helper.CDTBHashes.local_dir)
        elif hash_id == 1:
            return setting.get('ExtractedHashes.local_dir', hash_helper.ExtractedHashes.local_dir)
        else:
            return setting.get('CustomHashes.local_dir', hash_helper.CustomHashes.local_dir)

    hash_names = ('CDTB', 'Extracted', 'Custom')
    hash_size_labels = []

    class HashSizeBridge(QObject):
        completed = Signal(object)

        def __init__(self):
            super().__init__(widget)

        @Slot(object)
        def apply(self, sizes):
            for hash_id, size in enumerate(sizes):
                hash_size_labels[hash_id].setText(
                    f'📖 {hash_names[hash_id]}: [{size}] {get_hash_path(hash_id)}'
                )

    hash_size_bridge = HashSizeBridge()
    hash_size_bridge.completed.connect(hash_size_bridge.apply)

    def refresh_hash_sizes():
        for hash_id, label in enumerate(hash_size_labels):
            label.setText(
                f'📖 {hash_names[hash_id]}: [Calculating…] {get_hash_path(hash_id)}'
            )

        def calculate_sizes():
            # Directory creation and recursive scans run only after the GUI
            # has been shown. The startup hash-sync worker may call init too;
            # its lock keeps path setup and directory creation consistent.
            hash_helper.init()
            calculators = (
                hash_helper.CDTBHashes.calculate_size,
                hash_helper.ExtractedHashes.calculate_size,
                hash_helper.CustomHashes.calculate_size,
            )
            sizes = []
            for calculate in calculators:
                try:
                    sizes.append(calculate())
                except Exception as error:
                    print(f'hash_helper: Error: Calculate size: {error}')
                    sizes.append('Unavailable')
            hash_size_bridge.completed.emit(sizes)

        helper.SafeThread.start('hash_helper_sizes', calculate_sizes)

    def set_hash_path(hash_id):
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(widget, 'Select hash folder', setting.get('qtGUI.default_folder', ''))
        if dirpath != '':
            abspath = lepath.abs(dirpath)
            abspath_cdtb = lepath.abs(hash_helper.CDTBHashes.local_dir)
            abspath_extracted = lepath.abs(hash_helper.ExtractedHashes.local_dir)
            abspath_custom = lepath.abs(hash_helper.CustomHashes.local_dir)
            if hash_id == 0:
                if abspath in (abspath_extracted, abspath_custom):
                    raise Exception(f'hash_helper: Error: Set hash path: {abspath} is already selected as another hash path. All hash paths must be different.')
                sync_lock = hash_helper.CDTBHashes._sync_lock
                if not sync_lock.acquire(blocking=False):
                    QMessageBox.warning(
                        widget,
                        'CDTB sync in progress',
                        'The CDTB hashes are currently syncing. Try changing the folder again after the sync finishes.',
                    )
                    return
                try:
                    hash_helper.CDTBHashes.local_dir = abspath
                    hash_helper.CDTBHashes.etag_path = lepath.join(
                        abspath, 'etag.json'
                    )
                    hash_helper.CDTBHashes.sync_marker_path = lepath.join(
                        abspath, '.sync-complete'
                    )
                    hash_helper.CDTBHashes.ETAG = {}
                    setting.set('CDTBHashes.local_dir', abspath)
                    setting.save()
                finally:
                    sync_lock.release()
            elif hash_id == 1:
                if abspath in (abspath_cdtb, abspath_custom):
                    raise Exception(f'hash_helper: Error: Set hash path: {abspath} is already selected as another hash path. All hash paths must be different.')
                hash_helper.ExtractedHashes.local_dir = abspath
                setting.set('ExtractedHashes.local_dir', abspath)
                setting.save()
            else:
                if abspath in (abspath_cdtb, abspath_extracted):
                    raise Exception(f'hash_helper: Error: Set hash path: {abspath} is already selected as another hash path. All hash paths must be different.')
                hash_helper.CustomHashes.local_dir = abspath
                setting.set('CustomHashes.local_dir', abspath)
                setting.save()
            refresh_hash_sizes()

    def open_hash_path(hash_id):
        paths = (
            hash_helper.CDTBHashes.local_dir,
            hash_helper.ExtractedHashes.local_dir,
            hash_helper.CustomHashes.local_dir,
        )
        path = lepath.abs(paths[hash_id])
        # On a fresh install these directories are created after the first
        # frame; preserve the Open button's original create-if-missing behavior.
        os.makedirs(path, exist_ok=True)
        os.startfile(path)
    
    for hash_id, hash_name in enumerate(hash_names):
        layout2 = QHBoxLayout()
        label = QLabel(f'📖 {hash_name}: [Calculating…] {get_hash_path(hash_id)}')
        label.setMinimumWidth(0)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hash_size_labels.append(label)
        layout2.addWidget(label, stretch=8)
        button = QToolButton()
        button.setText('🛠️ Change')
        button.clicked.connect(lambda event, id=hash_id: set_hash_path(id))
        layout2.addWidget(button, stretch=1)
        button = QToolButton()
        button.setText('📂 Open')
        button.clicked.connect(lambda event, id=hash_id: open_hash_path(id))
        layout2.addWidget(button, stretch=1)
        layout.addLayout(layout2)

    # Defer directory creation and recursive size scans until the event
    # loop resumes after the complete first window has been shown.
    QTimer.singleShot(0, refresh_hash_sizes)

    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('❌ Clear Custom hashes')
    button.clicked.connect(lambda event: hash_helper.CustomHashes.reset_custom_hashes(*hash_helper.ALL_HASHES))
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('❌ Clear Extract hash')
    button.clicked.connect(lambda event: hash_helper.ExtractedHashes.clear_extract_hashes(*hash_helper.ALL_HASHES))
    layout2.addWidget(button)
    layout2.addStretch()
    layout.addLayout(layout2)

    # extract hash
    def extract_hash(isfile):
        dialog = QFileDialog()
        final_paths = []
        if isfile:
            filepaths = dialog.getOpenFileNames(
                widget, 
                f'Select WADs',
                setting.get('qtGUI.default_folder', ''),
                f'WAD Files (*.wad.client)'
            )
            if len(filepaths[0]) > 0:
                final_paths += filepaths[0]
        else:
            dirpath = dialog.getExistingDirectory(
                widget,
                f'Select Folder',
                setting.get('qtGUI.default_folder', ''),
            )
            if dirpath != '':
                for root, dirs, files in os.walk(dirpath):
                    for file in files:
                        if file.lower().endswith(('.bin', '.skn', '.skl', '.wad.client')):
                            final_paths.append(lepath.join(root, file))
        final_path_count = len(final_paths)
        if  final_path_count > 0:
            def extract_thrd():
                hash_helper.ExtractedHashes.extract(*final_paths)
            helper.SafeThread.start('hash_helper', extract_thrd)

    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('📦 Extract from WADs')
    button.clicked.connect(lambda event: extract_hash(True))
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('📁 Extract from Folder')
    button.clicked.connect(lambda event: extract_hash(False))
    layout2.addWidget(button)
    layout2.addStretch()
    layout.addLayout(layout2)

    def add_custom_hash_entries(filename, raws, hashes):
        if len(raws) != len(hashes):
            print(
                f'hash_helper: Error: Cannot add {filename}: '
                f'{len(raws)} names but {len(hashes)} hashes.'
            )
            return
        try:
            result = hash_helper.CustomHashes.add_hashes(
                filename, zip(hashes, raws)
            )
        except Exception as e:
            print(f'hash_helper: Error: Add custom hashes to {filename}: {e}')
            return
        message = (
            f"hash_helper: Finish: {filename}: added {result['added']}, "
            f"updated {result['updated']}, skipped {result['skipped_known']} "
            f"already in CDTB/extracted, skipped {result['skipped_custom']} "
            f"already in custom, removed {result['removed_pollution']} old merged rows."
        )
        if result['exists']:
            message += (
                f" Stored {result['stored']} custom hashes in {result['path']}"
            )
        else:
            message += ' No custom file was needed; no unique custom hashes remain.'
        print(message)

    # generate bin hash
    layout2 = QHBoxLayout()
    layout3 = QVBoxLayout()
    label = QLabel('🤖 Generate BIN hash:')
    label.setMinimumHeight(40)
    layout3.addWidget(label, stretch=1)
    textedit = QPlainTextEdit()
    layout3.addWidget(textedit, stretch=99) 
    layout2.addLayout(layout3, stretch=1)
    layout3 = QVBoxLayout()
    layout4 = QHBoxLayout()
    def add_bin_hash(binhash_name):
        raws = [text for text in textedit.toPlainText().splitlines() if text != '']
        hashes = [text for text in textedit2.toPlainText().splitlines() if text != '']
        if not raws:
            return
        filename = f'hashes.bin{binhash_name.lower()}.txt'
        add_custom_hash_entries(filename, raws, hashes)
    for binhash_name in ['Entries', 'Fields', 'Types', 'Hashes']:
        button = QToolButton()
        button.setText('✍️ '+binhash_name)
        button.clicked.connect(lambda event, binhash_name=binhash_name: add_bin_hash(binhash_name))
        layout4.addWidget(button)
    layout4.addStretch()
    layout3.addLayout(layout4, stretch=1)
    textedit2 = QPlainTextEdit()
    textedit2.setReadOnly(True)
    layout3.addWidget(textedit2, stretch=99) 
    layout2.addLayout(layout3, stretch=1)
    layout.addLayout(layout2)
    def input_text():
        textedit2.clear()
        textedit2.setPlainText('\n'.join([pyRitoFile.bin.BINHasher.raw_to_hex(text) if text != '' else '' for text in textedit.toPlainText().split('\n')]))
    textedit.textChanged.connect(input_text)
    
    # generate wad hash
    layout2 = QHBoxLayout()
    layout3 = QVBoxLayout()
    label = QLabel('🤖 Generate WAD hash:')
    label.setMinimumHeight(40)
    layout3.addWidget(label, stretch=1)
    textedit3 = QPlainTextEdit()
    layout3.addWidget(textedit3, stretch=99) 
    layout2.addLayout(layout3, stretch=1)
    layout3 = QVBoxLayout()
    layout4 = QHBoxLayout()
    def add_wad_hash(wadhash_name):
        raws = [text for text in textedit3.toPlainText().splitlines() if text != '']
        hashes = [text for text in textedit4.toPlainText().splitlines() if text != '']
        if not raws:
            return
        filename = f'hashes.{wadhash_name.lower()}.txt'
        add_custom_hash_entries(filename, raws, hashes)
    for wadhash_name in ['Game', 'Lcu']:
        button = QToolButton()
        button.setText('✍️ '+wadhash_name)
        button.clicked.connect(lambda event, wadhash_name=wadhash_name: add_wad_hash(wadhash_name))
        layout4.addWidget(button)
    layout4.addStretch()
    layout3.addLayout(layout4, stretch=1)
    textedit4 = QPlainTextEdit()
    textedit4.setReadOnly(True)
    layout3.addWidget(textedit4, stretch=99) 
    layout2.addLayout(layout3, stretch=1)
    layout.addLayout(layout2)
    def input_text():
        textedit4.clear()
        textedit4.setPlainText('\n'.join([pyRitoFile.wad.WADHasher.raw_to_hex(text) if text != '' else '' for text in textedit3.toPlainText().split('\n')]))
    textedit3.textChanged.connect(input_text)


    layout.addStretch()
    widget.setLayout(layout)

    # drag and drop 
    def dnd_cmd(paths):
        files = [] 
        for path in paths:
            if os.path.isdir(path):
                files.extend(
                    file for file in lepath.walk(path, lambda f: True)
                    if file.lower().endswith(('.bin', '.skn', '.skl', '.wad.client'))
                )
            elif path.lower().endswith(('.bin', '.skn', '.skl', '.wad.client')):
                files.append(path)
        def extract_thrd():
            hash_helper.ExtractedHashes.extract(*files)
        helper.SafeThread.start('hash_helper', extract_thrd) 
    helper.link_dnd_cmd(widget, dnd_cmd)

def build_mask_viewer(widget: QWidget):
    from .. import hash_helper, mask_viewer, pyRitoFile, file_inspector
    hash_helper.init(create_dirs=False)
    layout = QVBoxLayout()

    # Browse layout.
    layout2 = QGridLayout()

    def browse(line, title, file_type):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget,
            title,
            setting.get('qtGUI.default_folder', ''),
            f'{file_type} Files (*.{file_type.lower()})'
        )
        if filepath[0]:
            line.setText(filepath[0])

    skl_line = QLineEdit()
    layout2.addWidget(skl_line, 0, 0)
    button = QToolButton()
    button.setText('🦴 Browse SKL')
    button.setMinimumWidth(260)
    button.clicked.connect(
        lambda event, line=skl_line:
            browse(line, 'Select SKL', 'SKL')
    )
    layout2.addWidget(button, 0, 1)

    anm_bin_line = QLineEdit()
    layout2.addWidget(anm_bin_line, 1, 0)
    button = QToolButton()
    button.setText('📝 Browse Animation BIN')
    button.setMinimumWidth(260)
    button.clicked.connect(
        lambda event, line=anm_bin_line:
            browse(line, 'Select Animation BIN', 'BIN')
    )
    layout2.addWidget(button, 1, 1)
    layout.addLayout(layout2)

    table = QTableWidget()

    class WeightValidate(QItemDelegate):
        def createEditor(self, parent, option, index):
            editor = QLineEdit(parent)
            editor.setInputMask('0.000')
            return editor

    weight_validate = WeightValidate()
    table.setItemDelegate(weight_validate)
    qtwidgets.mask_viewer_bin_file = None
    # Keep original BIN hash keys separate from human-readable headers.
    mask_column_keys = []

    action_layout = QHBoxLayout()
    load_button = QToolButton()
    load_button.setText('🗿 Load')
    action_layout.addWidget(load_button)

    clear_button = QToolButton()
    clear_button.setText('❌ Clear')
    action_layout.addWidget(clear_button)

    save_button = QToolButton()
    save_button.setText('💾 Save as')
    action_layout.addWidget(save_button)

    action_layout.addWidget(
        QLabel('💡 Correct weight value range: [0.000-1.000]')
    )
    action_layout.addStretch()
    layout.addLayout(action_layout)
    layout.addWidget(table, stretch=1)

    # A preload is split into two stages. Parsing produces reusable BIN/SKL
    # data first; hash-name resolution then runs independently. Pressing Load
    # during stage two only waits for that lookup and never parses the files
    # again.
    preload = {
        'generation': 0,
        'active': False,
        'active_generation': None,
        'phase': None,
        'requested': False,
        'pending_load': False,
        'parsed': None,
        'result': None,
        'error': None,
    }

    def path_signature(path):
        try:
            stat = os.stat(path)
        except OSError:
            return None
        return (
            os.path.normcase(os.path.abspath(path)),
            stat.st_size,
            getattr(stat, 'st_mtime_ns', int(stat.st_mtime * 1_000_000_000)),
            getattr(stat, 'st_ino', 0),
        )

    def current_paths():
        return skl_line.text().strip(), anm_bin_line.text().strip()

    def hash_file_signature():
        filename = 'hashes.binhashes.txt'
        paths = (
            os.path.join(hash_helper.ExtractedHashes.local_dir, filename),
            os.path.join(hash_helper.CDTBHashes.local_dir, filename),
            os.path.join(hash_helper.CustomHashes.local_dir, filename),
        )
        return (paths, hash_helper.CustomHashes._file_signature(paths))

    def parsed_is_current(parsed):
        if not parsed:
            return False
        skl_path, animation_path = current_paths()
        return (
            parsed['skl_path'] == skl_path
            and parsed['animation_path'] == animation_path
            and parsed['skl_signature'] == path_signature(skl_path)
            and parsed['animation_signature'] == path_signature(animation_path)
        )

    def result_is_current(result):
        return (
            result is not None
            and parsed_is_current(result)
            and result['hash_signature'] == hash_file_signature()
        )

    bridge = _MaskViewerPreloadBridge(widget)

    def render_table(result):
        nonlocal mask_column_keys
        mask_column_keys = result['mask_column_keys']
        qtwidgets.mask_viewer_bin_file = result['bin_file']

        joint_names = result['joint_names']
        mask_names = result['mask_names']
        weights = result['weights']

        updates_enabled = table.updatesEnabled()
        sorting_enabled = table.isSortingEnabled()
        table.setUpdatesEnabled(False)
        table.setSortingEnabled(False)
        try:
            table.clear()
            table.setRowCount(len(joint_names))
            table.setColumnCount(len(mask_names))
            table.setHorizontalHeaderLabels(mask_names)
            table.setVerticalHeaderLabels(joint_names)
            for column, column_weights in enumerate(weights):
                for row in range(len(joint_names)):
                    try:
                        weight = column_weights[row]
                    except (IndexError, KeyError, TypeError):
                        weight = 0.0
                    table.setItem(
                        row, column, QTableWidgetItem(str(weight))
                    )
        finally:
            table.setSortingEnabled(sorting_enabled)
            table.setUpdatesEnabled(updates_enabled)

        print(
            f"mask_viewer: Finish: Load table: {result['animation_path']}"
        )

    def finish_pending_error(error):
        preload['pending_load'] = False
        load_button.setEnabled(True)
        load_button.setText('🗿 Load')
        QMessageBox.warning(
            widget,
            'Mask Viewer',
            f'Could not prepare the selected files: {error}',
        )

    def start_hash_lookup(generation, parsed):
        if preload['active']:
            return
        if generation != preload['generation'] or not parsed_is_current(parsed):
            preload['parsed'] = None
            preload['result'] = None
            preload['requested'] = True
            start_preload()
            return

        preload['active'] = True
        preload['active_generation'] = generation
        preload['phase'] = 'hashes'

        def hash_worker():
            result = None
            error = None
            try:
                signature_before = hash_file_signature()
                lookup = hash_helper.Storage.read_mask_viewer_hashes(
                    parsed['mask_column_keys']
                )
                signature_after = hash_file_signature()

                # If the table files changed during lookup, let the existing
                # signature-aware cache refresh once against the new files.
                if signature_after != signature_before:
                    lookup = hash_helper.Storage.read_mask_viewer_hashes(
                        parsed['mask_column_keys']
                    )
                    signature_after = hash_file_signature()

                result = dict(parsed)
                result['mask_names'] = [
                    lookup.get(key, key)
                    for key in parsed['mask_column_keys']
                ]
                result['hash_signature'] = signature_after
            except Exception as exception:
                error = str(exception) or exception.__class__.__name__

            bridge.completed.emit(generation, result, error)

        threading.Thread(
            target=hash_worker,
            name='ltmao-mask-viewer-hashes',
            daemon=True,
        ).start()

    def apply_parsed(generation, parsed, error):
        if preload['active_generation'] != generation:
            return

        preload['active'] = False
        preload['active_generation'] = None
        preload['phase'] = None

        if generation != preload['generation']:
            if preload['requested']:
                start_preload()
            return

        if error:
            preload['error'] = error
            if preload['pending_load']:
                finish_pending_error(error)
            else:
                print(f'mask_viewer: Error: Preload parsing: {error}')
            return

        if not parsed_is_current(parsed):
            preload['parsed'] = None
            preload['result'] = None
            preload['error'] = 'The selected files changed while being read.'
            if preload['pending_load']:
                finish_pending_error(preload['error'])
            return

        preload['parsed'] = parsed
        preload['result'] = None
        preload['error'] = None
        start_hash_lookup(generation, parsed)

    def apply_hashes(generation, result, error):
        if preload['active_generation'] != generation:
            return

        preload['active'] = False
        preload['active_generation'] = None
        preload['phase'] = None

        if generation != preload['generation']:
            if preload['requested']:
                start_preload()
            return

        if error:
            # Keep the parsed files so another Load attempt resumes at the
            # hash stage rather than repeating SKL/BIN parsing.
            preload['result'] = None
            preload['error'] = error
            if preload['pending_load']:
                finish_pending_error(error)
            else:
                print(f'mask_viewer: Error: Hash preload: {error}')
        elif result_is_current(result):
            preload['result'] = result
            preload['error'] = None
            preload['requested'] = False
            if preload['pending_load']:
                preload['pending_load'] = False
                load_button.setEnabled(True)
                load_button.setText('🗿 Load')
                render_table(result)
        else:
            # A hash source changed during the job. Reuse the parsed BIN and
            # rerun only the lightweight targeted hash lookup.
            preload['result'] = None
            preload['error'] = None
            start_hash_lookup(generation, preload['parsed'])

    bridge.parsed_callback = apply_parsed
    bridge.completed_callback = apply_hashes

    def start_preload():
        if preload['active']:
            return

        skl_path, animation_path = current_paths()
        if (
            not skl_path or not animation_path
            or not os.path.isfile(skl_path)
            or not os.path.isfile(animation_path)
        ):
            preload['requested'] = False
            if preload['pending_load']:
                finish_pending_error(
                    'Select an existing SKL and Animation BIN first.'
                )
            return

        generation = preload['generation']
        preload['requested'] = False
        preload['error'] = None

        # If the files are already parsed, a stale/missing hash result only
        # needs the hash stage. This is also how Load resumes after a lookup
        # error without resetting the parsed Animation BIN.
        if parsed_is_current(preload['parsed']):
            if result_is_current(preload['result']):
                if preload['pending_load']:
                    preload['pending_load'] = False
                    load_button.setEnabled(True)
                    load_button.setText('🗿 Load')
                    render_table(preload['result'])
                return
            start_hash_lookup(generation, preload['parsed'])
            return

        preload['parsed'] = None
        preload['result'] = None
        preload['active'] = True
        preload['active_generation'] = generation
        preload['phase'] = 'parsing'
        skl_signature = path_signature(skl_path)
        animation_signature = path_signature(animation_path)

        def parse_worker():
            parsed = None
            error = None
            try:
                # SKL joint names are already plain strings in the SKL.
                with file_inspector._mapped_file(skl_path) as mapped:
                    skl_file = file_inspector._read_parser(
                        skl_path, pyRitoFile.skl.SKL(), 'read', mapped
                    )
                joint_names = [
                    f'[{joint_id}] {joint.name}'
                    for joint_id, joint in enumerate(skl_file.joints)
                ]

                # Keep the BIN's original hashes intact for safe saving.
                with file_inspector._mapped_file(animation_path) as mapped:
                    bin_file = file_inspector._read_parser(
                        animation_path, pyRitoFile.bin.BIN(), 'read', mapped,
                        fast_hash_width=True,
                    )

                # Extract the map keys, but do not read any hash table here.
                mask_data = mask_viewer.get_weights(bin_file)
                mask_column_keys = list(mask_data)
                parsed = {
                    'skl_path': skl_path,
                    'animation_path': animation_path,
                    'skl_signature': skl_signature,
                    'animation_signature': animation_signature,
                    'bin_file': bin_file,
                    'joint_names': joint_names,
                    'mask_column_keys': mask_column_keys,
                    'weights': [
                        mask_data[key] for key in mask_column_keys
                    ],
                }
                if (
                    path_signature(skl_path) != skl_signature
                    or path_signature(animation_path) != animation_signature
                ):
                    raise RuntimeError(
                        'A selected file changed while it was being parsed.'
                    )
            except Exception as exception:
                error = str(exception) or exception.__class__.__name__

            bridge.parsed.emit(generation, parsed, error)

        threading.Thread(
            target=parse_worker,
            name='ltmao-mask-viewer-parse',
            daemon=True,
        ).start()

    def paths_changed(*_args):
        preload['generation'] += 1
        preload['parsed'] = None
        preload['result'] = None
        preload['error'] = None
        preload['pending_load'] = False
        preload['requested'] = False
        debounce_timer.stop()
        load_button.setEnabled(True)
        load_button.setText('🗿 Load')

        skl_path, animation_path = current_paths()
        if (
            skl_path and animation_path
            and os.path.isfile(skl_path)
            and os.path.isfile(animation_path)
        ):
            preload['requested'] = True
            debounce_timer.start()

    debounce_timer = QTimer(widget)
    debounce_timer.setSingleShot(True)
    debounce_timer.setInterval(180)
    debounce_timer.timeout.connect(start_preload)
    skl_line.textChanged.connect(paths_changed)
    anm_bin_line.textChanged.connect(paths_changed)

    def load_table():
        skl_path, animation_path = current_paths()
        if (
            not skl_path or not animation_path
            or not os.path.isfile(skl_path)
            or not os.path.isfile(animation_path)
        ):
            QMessageBox.warning(
                widget,
                'Mask Viewer',
                'Select an existing SKL and Animation BIN first.',
            )
            return

        if result_is_current(preload['result']):
            render_table(preload['result'])
            return

        preload['pending_load'] = True
        load_button.setEnabled(False)
        load_button.setText('⌛ Loading...')
        debounce_timer.stop()

        # If this selection is already being prepared, attach to that work.
        # Only queue another preload when the active worker belongs to an
        # older selection whose result will be discarded.
        if preload['active']:
            preload['requested'] = (
                preload['active_generation'] != preload['generation']
            )
            return

        preload['requested'] = True
        start_preload()

    def save_table():
        if qtwidgets.mask_viewer_bin_file is None:
            return
        dialog = QFileDialog()
        filepath = dialog.getSaveFileName(
            widget,
            'Save Animation BIN as',
            setting.get('qtGUI.default_folder', ''),
            'BIN Files (*.bin)'
        )
        if filepath[0]:
            final_path = filepath[0]
            mask_data = {}
            for column, mask_key in enumerate(mask_column_keys):
                weights = [
                    float(table.item(row, column).text())
                    for row in range(table.rowCount())
                ]
                mask_data[mask_key] = weights
            mask_viewer.set_weights(
                qtwidgets.mask_viewer_bin_file, mask_data
            )
            qtwidgets.mask_viewer_bin_file.write(final_path)
            print(f'mask_viewer: Finish: Save table: {final_path}')

    def clear_table():
        nonlocal mask_column_keys
        preload['pending_load'] = False
        load_button.setEnabled(True)
        load_button.setText('🗿 Load')
        qtwidgets.mask_viewer_bin_file = None
        mask_column_keys = []
        table.clear()
        table.setRowCount(0)
        table.setColumnCount(0)
        print('mask_viewer: Finish: Clear table.')

    load_button.clicked.connect(load_table)
    clear_button.clicked.connect(clear_table)
    save_button.clicked.connect(save_table)

    layout.addStretch()
    widget.setLayout(layout)

    def dnd_cmd(paths):
        for path in paths:
            lower_path = path.lower()
            if lower_path.endswith('.skl'):
                skl_line.setText(path)
            elif lower_path.endswith('.bin'):
                anm_bin_line.setText(path)

    helper.link_dnd_cmd(widget, dnd_cmd)

def build_hacksaw(widget: QWidget):
    from . import hacksaw_page
    hacksaw_page.build(widget)

def build_mandown(widget: QWidget):
    from . import mandown_page
    mandown_page.build(widget)

def build_hapiBin(widget: QWidget):
    from .. import hapiBin

    layout = QVBoxLayout()

    # Help text and backup preference.
    layout2 = QHBoxLayout()
    label = QLabel("""
💡 Target type (if needed) must match source type.
    📝 BIN: run functions directly on the selected BIN.
    📁 Folder: run functions on BINs inside WADs or subfolders.
Hover over a function button to see its description.
    """)
    layout2.addWidget(label, stretch=99)

    backup_checkbox = QCheckBox('💿 Backup file')
    backup_checkbox.setChecked(setting.get('hapiBin.backup', True))

    def backup_cmd():
        setting.set('hapiBin.backup', backup_checkbox.isChecked())
        setting.save()

    backup_checkbox.clicked.connect(backup_cmd)
    layout2.addWidget(backup_checkbox, stretch=1)
    layout.addLayout(layout2)

    # Source and target selectors.
    def browse_cmd(line, browse_type):
        dialog = QFileDialog()
        final_path = ''
        if browse_type == 'BIN':
            filepath = dialog.getOpenFileName(
                widget,
                'Select BIN',
                setting.get('qtGUI.default_folder', ''),
                'BIN Files (*.bin)',
            )[0]
            if filepath:
                final_path = filepath
        else:
            dirpath = dialog.getExistingDirectory(
                widget,
                'Select Folder',
                setting.get('qtGUI.default_folder', ''),
            )
            if dirpath:
                final_path = dirpath

        if final_path:
            line.setText(final_path)

    src_line = QLineEdit()
    src_line.setPlaceholderText('Source BIN or Folder')
    layout.addWidget(src_line)

    layout2 = QHBoxLayout()
    layout2.addStretch()
    for browse_type in ('BIN', 'Folder'):
        button = QToolButton()
        button.setText(f'🏹 Browse Source {browse_type}')
        button.clicked.connect(
            lambda checked=False, line=src_line, kind=browse_type:
                browse_cmd(line, kind)
        )
        layout2.addWidget(button)
    layout.addLayout(layout2)

    dst_line = QLineEdit()
    dst_line.setPlaceholderText('Target BIN or Folder (when required)')
    layout.addWidget(dst_line)

    layout2 = QHBoxLayout()
    layout2.addStretch()
    for browse_type in ('BIN', 'Folder'):
        button = QToolButton()
        button.setText(f'🎯 Browse Target {browse_type}')
        button.clicked.connect(
            lambda checked=False, line=dst_line, kind=browse_type:
                browse_cmd(line, kind)
        )
        layout2.addWidget(button)
    layout.addLayout(layout2)

    def run_hp_command(hp_command, require_dst):
        def run_hp_thread():
            hapiBin.Helper.run_command(
                src=src_line.text(),
                dst=dst_line.text(),
                hp_command=hp_command,
                require_dst=require_dst,
                backup=setting.get('hapiBin.backup', True),
            )

        helper.SafeThread.start('hapiBin', run_hp_thread)

    # Match HAI's original HapiBin layout: the operation grid is the
    # scroll area's own layout, so it expands with the tab instead of putting
    # a separately-sized content widget inside a scrolling viewport.
    scrollarea = QScrollArea()
    button_grid = QGridLayout()
    row_index = 0
    col_index = 0
    for name, description, hp_command, require_dst in hapiBin.Helper.qt_datas:
        button = QToolButton()
        button.setText(name)
        button.setToolTip(description)
        button.clicked.connect(
            lambda checked=False, command=hp_command, needs_target=require_dst:
                run_hp_command(command, needs_target)
        )
        button_grid.addWidget(button, row_index, col_index)
        col_index += 1
        if col_index > 1:
            col_index = 0
            row_index += 1

    # Keep the two button columns at their natural widths, with the spare
    # space at the right and below the final row.
    button_grid.setRowStretch(button_grid.rowCount(), 1)
    button_grid.setColumnStretch(button_grid.columnCount(), 1)
    scrollarea.setLayout(button_grid)
    layout.addWidget(scrollarea, stretch=999)

    widget.setLayout(layout)


def build_bumpath(widget: QWidget):
    from types import SimpleNamespace

    layout = QVBoxLayout()

    # main layout
    layout2 = QHBoxLayout()
    layout.addLayout(layout2, stretch=99)

    # left layout
    layout3 = QVBoxLayout()
    layout2.addLayout(layout3, stretch=3)

    # source directories
    layout4 = QVBoxLayout()
    layout3.addLayout(layout4, stretch=5)
    dir_button = QToolButton()
    dir_button.setText('📁 Add Source Folders')
    layout4.addWidget(dir_button)

    dir_widget = QWidget()
    dir_scrollarea = QScrollArea()
    dir_scrollarea.setWidget(dir_widget)
    dir_scrollarea.setWidgetResizable(True)
    dir_layout = QVBoxLayout()
    dir_layout.widgets = []
    dir_layout.addStretch()
    dir_widget.setLayout(dir_layout)
    layout4.addWidget(dir_scrollarea, stretch=1)

    # Only root SkinN BINs are selectable. Rows can aggregate several
    # character folders; the worker still indexes every BIN for linked reads.
    layout5 = QVBoxLayout()
    layout3.addLayout(layout5, stretch=5)
    layout8 = QHBoxLayout()
    layout8.addWidget(QLabel('🎭 Select Skins: '))
    select_all_checkbox = QCheckBox('Select All')
    select_all_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout8.addWidget(select_all_checkbox)
    layout8.addStretch()
    layout5.addLayout(layout8)

    skin_list_view = QListView()
    skin_list_view.setUniformItemSizes(True)
    skin_list_view.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
    )
    skin_model = _BumpathSkinModel(skin_list_view)
    skin_list_view.setModel(skin_model)
    skin_list_view.setItemDelegate(_BumpathCheckDelegate(skin_list_view))
    skin_list_view.setEditTriggers(
        QAbstractItemView.EditTrigger.NoEditTriggers
    )
    layout5.addWidget(skin_list_view, stretch=1)

    # right layout
    layout6 = QVBoxLayout()
    layout2.addLayout(layout6, stretch=7)
    layout9 = QHBoxLayout()
    layout9.addWidget(QLabel('🌳 Scanned Tree:'))
    layout9.addStretch()
    missing_checkbox = QCheckBox()
    missing_checkbox.setText('🔴 Show Missing Files Only')
    missing_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    layout9.addWidget(missing_checkbox)
    layout6.addLayout(layout9)

    treeview = _ExpandableGroupHoverTreeView()
    treeview.setHeaderHidden(True)
    # Every row is one line of text. Telling Qt so keeps large trees fast to
    # expand, scroll and refresh.
    treeview.setUniformRowHeights(True)
    treeview.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
    )

    # This state object is GUI-side only. The engine and its large caches live
    # in the dedicated worker process.
    bum = SimpleNamespace(
        source_dirs=[],
        scanned_tree={},
        entry_prefix={},
        entry_name={},
        default_prefix=setting.get('bumpath.prefix', 'bum'),
    )
    qtwidgets.bum = bum

    tree_model = _BumpathTreeModel(bum, treeview)
    treeview.setModel(tree_model)
    treeview.setItemDelegate(_ExpandableGroupHoverDelegate(treeview))
    layout6.addWidget(treeview, stretch=1)

    shortcut = QShortcut(QKeySequence('/'), treeview)
    shortcut.activated.connect(treeview.collapseAll)
    shortcut2 = QShortcut(QKeySequence('*'), treeview)
    shortcut2.activated.connect(treeview.expandAll)

    # action layout
    layout7 = QHBoxLayout()
    layout7.setSpacing(4)
    reset_button = QToolButton()
    reset_button.setText('❌ Reset')
    reset_button.setMinimumWidth(130)
    layout7.addWidget(reset_button)

    ignore_checkbox = QCheckBox()
    ignore_checkbox.setText('🚫 Ignore Missing Files')
    ignore_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    ignore_checkbox.setChecked(
        setting.get('bumpath.ignore_missing', True)
    )

    def ignore_cmd():
        setting.set('bumpath.ignore_missing', ignore_checkbox.isChecked())
        setting.save()

    ignore_checkbox.clicked.connect(ignore_cmd)
    layout7.addWidget(ignore_checkbox)

    combine_checkbox = QCheckBox()
    combine_checkbox.setText('🧬 Combine Linked BINs to Source BINs')
    combine_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    combine_checkbox.setChecked(
        setting.get('bumpath.combine_linked', False)
    )

    def combine_cmd():
        setting.set('bumpath.combine_linked', combine_checkbox.isChecked())
        setting.save()

    combine_checkbox.clicked.connect(combine_cmd)

    skip_audio_checkbox = QCheckBox()
    skip_audio_checkbox.setText('🔇 Skip Audio Files')
    skip_audio_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    skip_audio_checkbox.setChecked(
        setting.get('bumpath.skip_audio_files', False)
    )

    def skip_audio_cmd():
        setting.set(
            'bumpath.skip_audio_files', skip_audio_checkbox.isChecked()
        )
        setting.save()

    skip_audio_checkbox.clicked.connect(skip_audio_cmd)
    layout7.addWidget(skip_audio_checkbox)
    layout7.addStretch()

    prefix_layout = QHBoxLayout()
    prefix_layout.setContentsMargins(0, 0, 0, 0)
    prefix_layout.setSpacing(2)
    edit_line = QLineEdit()
    edit_line.setText(bum.default_prefix)
    edit_line.setMinimumWidth(80)
    edit_line.setMaximumWidth(130)
    prefix_layout.addWidget(edit_line, stretch=1)
    edit_button = QToolButton()
    edit_button.setText('🔗 Apply Prefix')
    edit_button.setMinimumWidth(155)
    prefix_layout.addWidget(edit_button)
    layout7.addLayout(prefix_layout)

    bum_button = QToolButton()
    bum_button.setText('🍑 Bum')
    bum_button.setMinimumWidth(130)
    layout7.addWidget(bum_button)
    layout.addLayout(layout7, stretch=1)

    options_layout = QHBoxLayout()
    options_layout.addWidget(combine_checkbox)
    options_layout.addStretch()
    layout.addLayout(options_layout)

    worker = _BumpathWorkerClient(widget)
    widget.destroyed.connect(lambda *_: worker.shutdown())

    scan_state = {
        'generation': 0,
        'running': False,
        'pending': False,
        'importing': False,
        'exporting': False,
    }
    scan_timer = QTimer(widget)
    scan_timer.setSingleShot(True)
    scan_timer.setInterval(180)
    dir_control_buttons = []

    def set_scan_controls(busy=False):
        locked = (
            busy
            or scan_state['importing']
            or scan_state['exporting']
        )
        dir_button.setEnabled(not locked)
        reset_button.setEnabled(not locked)
        edit_button.setEnabled(not locked)
        bum_button.setEnabled(
            not locked
            and not scan_state['pending']
            and not scan_timer.isActive()
            and not scan_state['running']
        )
        # Keep BIN selection interactive during a scan. The running worker
        # receives only the newest debounced selection once it is idle.
        skin_list_view.setEnabled(
            not scan_state['importing']
            and not scan_state['exporting']
        )
        for control in dir_control_buttons:
            control.setEnabled(not locked)

    def expand_groups_in_batches(start=0):
        total = tree_model.rowCount()
        stop = min(total, start + 100)
        for row in range(start, stop):
            treeview.setExpanded(tree_model.index(row, 0), True)
        if stop < total:
            QTimer.singleShot(
                0, lambda next_start=stop: expand_groups_in_batches(next_start)
            )

    def render_scan_tree(scanned_tree):
        bum.scanned_tree = scanned_tree or {}
        tree_model.set_tree(bum.scanned_tree)
        # Expanding a huge result in one event-loop turn caused a visible pause.
        # Spread the same default-expanded state across multiple UI ticks.
        QTimer.singleShot(0, lambda: expand_groups_in_batches(0))

    def update_dir_layout():
        for dir_layout_widget in dir_layout.widgets:
            dir_layout_widget.setParent(None)
            dir_layout_widget.deleteLater()
        dir_layout.widgets = []
        dir_control_buttons.clear()
        for source_dir in bum.source_dirs:
            build_source_dir_widget(source_dir)

    def apply_source_snapshot(data):
        bum.source_dirs = list(data.get('source_dirs') or ())
        # Each row is one SkinN and carries every matching root BIN key.
        skin_model.set_entries(data.get('source_skins') or [])
        update_select_all_state()
        update_dir_layout()

    def request_scan():
        if scan_state['importing'] or scan_state['exporting']:
            return
        scan_state['generation'] += 1
        scan_state['pending'] = True
        bum_button.setEnabled(False)
        scan_timer.start()

    def source_operation_completed(response, scan_after=True):
        scan_state['importing'] = False
        if not response.get('ok'):
            print(
                'bumpath: Error: Source folder indexing: '
                + response.get('error', 'Unknown worker error.')
            )
            if response.get('traceback'):
                print(response['traceback'])
        else:
            apply_source_snapshot(response.get('data') or {})
            if not scan_after:
                # Reset unloads the worker's source index; don't leave the
                # temporary "Indexing source folders..." row in the tree.
                bum.scanned_tree = {}
                bum.entry_prefix = {}
                bum.entry_name = {}
                tree_model.set_tree({})
        set_scan_controls(False)
        if scan_after and response.get('ok'):
            request_scan()

    def start_source_operation(command, payload, scan_after=True):
        if (
            scan_state['running']
            or scan_state['importing']
            or scan_state['exporting']
        ):
            return
        scan_state['importing'] = True
        tree_model.set_status('⏳ Indexing source folders...')
        set_scan_controls(True)
        worker.request(
            command,
            payload,
            lambda response: source_operation_completed(
                response, scan_after=scan_after
            ),
        )

    # Source folder selection and drag/drop both index in the worker process.
    def select_source_dir():
        if (
            scan_state['running']
            or scan_state['importing']
            or scan_state['exporting']
        ):
            return
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            'Select Source Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if dirpath:
            start_source_operation('add_sources', {'paths': [dirpath]})

    dir_button.clicked.connect(lambda event: select_source_dir())

    def build_source_dir_widget(source_dir):
        source_dir_widget = QWidget()
        source_dir_layout = QHBoxLayout()

        up_button = QToolButton()
        up_button.setText('🔼')

        def move_source_dir(delta):
            if (
                scan_state['running']
                or scan_state['importing']
                or scan_state['exporting']
            ):
                return
            paths = list(bum.source_dirs)
            source_dir_id = paths.index(source_dir)
            target_id = source_dir_id + delta
            if 0 <= target_id < len(paths):
                paths[source_dir_id], paths[target_id] = (
                    paths[target_id], paths[source_dir_id]
                )
                start_source_operation(
                    'reorder_sources', {'paths': paths}
                )

        up_button.clicked.connect(lambda: move_source_dir(-1))
        source_dir_layout.addWidget(up_button)

        down_button = QToolButton()
        down_button.setText('🔽')
        down_button.clicked.connect(lambda: move_source_dir(1))
        source_dir_layout.addWidget(down_button)

        source_dir_layout.addWidget(QLabel(source_dir))
        source_dir_widget.setLayout(source_dir_layout)
        dir_layout.insertWidget(dir_layout.count() - 1, source_dir_widget)
        dir_layout.widgets.append(source_dir_widget)
        dir_control_buttons.extend((up_button, down_button))

    def update_select_all_state():
        total = skin_model.rowCount()
        checked = skin_model.checked_count()
        state = (
            Qt.CheckState.Checked
            if total > 0 and checked == total
            else Qt.CheckState.Unchecked
        )
        select_all_checkbox.setEnabled(total > 0)
        if select_all_checkbox.checkState() != state:
            select_all_checkbox.setCheckState(state)

    def select_all_cmd(checked):
        skin_model.set_all_checked(checked)

    select_all_checkbox.clicked.connect(select_all_cmd)

    def skin_selection_changed(_skin, _checked):
        if scan_state['importing'] or scan_state['exporting']:
            return
        update_select_all_state()
        request_scan()

    skin_model.checkedChanged.connect(skin_selection_changed)

    def update_scan_layout():
        if scan_state['importing'] or scan_state['exporting']:
            scan_state['pending'] = True
            return
        if scan_state['running']:
            scan_state['pending'] = True
            return

        scan_state['pending'] = False
        selected = skin_model.checked_keys()
        if not selected:
            bum.scanned_tree = {'All_BINs': {}}
            tree_model.set_tree({})
            set_scan_controls(False)
            return

        generation = scan_state['generation']
        scan_state['running'] = True
        set_scan_controls(True)
        tree_model.set_status('⏳ Scanning selected BINs...')

        worker.request(
            'scan',
            {
                'selected_bins': selected,
                'default_prefix': bum.default_prefix,
                'entry_prefix': dict(bum.entry_prefix),
            },
            lambda response, current_generation=generation:
                scan_completed(current_generation, response),
        )

    def scan_completed(generation, response):
        scan_state['running'] = False
        if generation != scan_state['generation']:
            scan_state['pending'] = True
            set_scan_controls(True)
            scan_timer.start(0)
            return

        scan_state['pending'] = False
        set_scan_controls(False)
        if not response.get('ok'):
            tree_model.set_status(
                '⚠️ Scan failed: ' + response.get('error', 'Unknown worker error.')
            )
            print(
                'bumpath: Error: Scan: '
                + response.get('error', 'Unknown worker error.')
            )
            if response.get('traceback'):
                print(response['traceback'])
            return

        data = response.get('data') or {}
        bum.entry_name = data.get('entry_name') or {}
        bum.entry_prefix = data.get('entry_prefix') or {}
        render_scan_tree(data.get('tree') or {})

    scan_timer.timeout.connect(update_scan_layout)

    def missing_checkbox_cmd():
        tree_model.set_missing_only(missing_checkbox.isChecked())
        QTimer.singleShot(0, lambda: expand_groups_in_batches(0))

    missing_checkbox.clicked.connect(missing_checkbox_cmd)

    def reset_cmd():
        if (
            scan_state['running']
            or scan_state['importing']
            or scan_state['exporting']
        ):
            return
        scan_timer.stop()
        scan_state['generation'] += 1
        scan_state['pending'] = False
        bum.source_dirs = []
        bum.scanned_tree = {}
        bum.entry_prefix = {}
        bum.entry_name = {}
        skin_model.set_entries([])
        update_select_all_state()
        update_dir_layout()
        tree_model.set_tree({})
        start_source_operation('reset', {}, scan_after=False)

    reset_button.clicked.connect(reset_cmd)

    def edit_cmd():
        if (
            scan_state['running']
            or scan_state['importing']
            or scan_state['exporting']
        ):
            return
        prefix = edit_line.text().strip()
        if (
            not prefix
            or prefix in ('.', '..')
            or '/' in prefix
            or '\\' in prefix
        ):
            raise Exception(
                'bumpath: Error: Set prefix: Prefix must be a single folder name.'
            )

        bum.default_prefix = prefix
        setting.set('bumpath.prefix', prefix)
        setting.save()

        selection_model = treeview.selectionModel()
        selected_indices = (
            selection_model.selectedIndexes()
            if selection_model is not None else []
        )
        selected_entries = {}
        for index in selected_indices:
            entry_hash = tree_model.entry_hash_for_index(index)
            if entry_hash and entry_hash != 'All_BINs':
                selected_entries[entry_hash] = True

        # With no selection, Apply Prefix affects every editable group.
        if not selected_entries and not selected_indices:
            for row in range(tree_model.rowCount()):
                entry_hash = tree_model.entry_hash_at(row)
                if entry_hash and entry_hash != 'All_BINs':
                    selected_entries[entry_hash] = True

        for entry_hash in selected_entries:
            bum.entry_prefix[entry_hash] = prefix
        tree_model.refresh_entries(selected_entries)

    edit_button.clicked.connect(edit_cmd)

    def export_completed(response):
        scan_state['exporting'] = False
        set_scan_controls(False)
        if not response.get('ok'):
            print(
                'bumpath: Error: Export: '
                + response.get('error', 'Unknown worker error.')
            )
            if response.get('traceback'):
                print(response['traceback'])
        else:
            result = response.get('data') or {}
            print(
                'bumpath: Finish: Export complete: '
                f"{result.get('bins_processed', 0)} BINs, "
                f"{result.get('assets_copied', 0)} assets, "
                f"{result.get('combined', 0)} linked BINs combined, "
                f"{result.get('vfx_split', 0)} VFX splits."
            )

    def bum_cmd():
        if (
            scan_state['running']
            or scan_state['pending']
            or scan_timer.isActive()
            or scan_state['importing']
            or scan_state['exporting']
        ):
            return

        selected = skin_model.checked_keys()
        if not selected:
            print(
                'bumpath: Error: No skin selected. '
                'Select at least one skin.'
            )
            return

        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            'Select Output Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if not dirpath:
            return

        scan_state['exporting'] = True
        set_scan_controls(True)
        worker.request(
            'export',
            {
                'output_dir': dirpath,
                'selected_bins': selected,
                'default_prefix': bum.default_prefix,
                'entry_prefix': dict(bum.entry_prefix),
                'ignore_missing': setting.get('bumpath.ignore_missing', True),
                'combine_linked': setting.get('bumpath.combine_linked', False),
                'skip_audio_files': skip_audio_checkbox.isChecked(),
            },
            export_completed,
        )

    bum_button.clicked.connect(bum_cmd)

    widget.setLayout(layout)

    def dnd_cmd(paths):
        if (
            scan_state['running']
            or scan_state['importing']
            or scan_state['exporting']
        ):
            print('bumpath: Wait for the current Bumpath operation to finish.')
            return
        dir_paths = [path for path in paths if os.path.isdir(path)]
        if dir_paths:
            start_source_operation('add_sources', {'paths': dir_paths})

    helper.link_dnd_cmd(widget, dnd_cmd)


def build_wad_tool(widget: QWidget):
    from .. import hash_helper, pyRitoFile, wad_tool
    hash_helper.init(create_dirs=False)
    layout = QVBoxLayout()

    qtwidgets.text_wad_paths = []
    qtwidgets.text_chunk_hashes = []
    # pack, unpack wad
    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('📦 WAD to Folder')
    def wad_to_dir():
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            'Select WAD',
            setting.get('qtGUI.default_folder', ''),
            f'WAD Files (*.wad.client)'
        )
        if len(filepath[0]) > 0:
            def wad_thrd(): 
                src = filepath[0]
                dst = lepath.ext(src, '.wad.client', '.wad')
                wad_tool.unpack(src, dst, wad_tool.read_hashtables([src]))
                print(f'wad_tool: Finish: Unpack {src}')
            helper.SafeThread.start('wad_tool', wad_thrd)
    button.clicked.connect(wad_to_dir)
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('📁 Folder to WAD')
    def dir_to_wad():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget, 
            'Select Folder',
            setting.get('qtGUI.default_folder', '')
        )
        if dirpath != '':
            def wad_thrd(): 
                src = dirpath
                dst = src
                if dst.endswith('.wad'):
                    dst += '.client'
                else:
                    if not dst.endswith('.wad.client'):
                        dst += '.wad.client'
                wad_tool.pack(src, dst)
                print(f'wad_tool: Finish: Pack {src}')
            helper.SafeThread.start('wad_tool', wad_thrd)
    button.clicked.connect(dir_to_wad)
    layout2.addWidget(button)
    layout2.addStretch()
    layout.addLayout(layout2)

    # bulk unpack
    layout.addSpacing(30)
    layout2 = QHBoxLayout()
    add_button = QToolButton()
    add_button.setText('📦 Add WADs')
    layout2.addWidget(add_button)
    scan_button = QToolButton()
    scan_button.setText('📁 Add WADs in Folder')
    layout2.addWidget(scan_button)
    clear_button = QToolButton()
    clear_button.setText('❌ Clear')
    layout2.addWidget(clear_button)
    filter_line = QLineEdit()
    filter_line.setPlaceholderText('🔎 Include keywords, press Enter to filter')
    layout2.addWidget(filter_line, stretch=1)
    layout.addLayout(layout2)
    # text view
    layout2 = QHBoxLayout()
    wad_text = QPlainTextEdit()
    wad_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    wad_text.setReadOnly(True)
    layout2.addWidget(wad_text, stretch=3)
    chunk_text = QPlainTextEdit()
    chunk_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    chunk_text.setReadOnly(True)
    layout2.addWidget(chunk_text, stretch=7)
    layout.addLayout(layout2, stretch=1)

    unpack_button = QToolButton()
    unpack_button.setText('🔪 Bulk Unpack')
    unpack_button.setMinimumWidth(300)
    layout.addWidget(unpack_button, alignment=Qt.AlignmentFlag.AlignHCenter)

    class WadChunkText(QObject):
        wad_text_singal = Signal(str)
        chunk_text_signal = Signal(str)

        def __init__(self, wad_text, chunk_text):
            QObject.__init__(self)
            self.wad_text_singal.connect(wad_text.setPlainText)
            self.chunk_text_signal.connect(chunk_text.setPlainText)
        
        def setPlainText(self, wad_text_content, chunk_text_content):
            if wad_text_content != None:
                self.wad_text_singal.emit(wad_text_content)
            if chunk_text_content != None:
                self.chunk_text_signal.emit(chunk_text_content)
    
    wadchunk_text = WadChunkText(wad_text, chunk_text)
    # add wads
    def add_wads(isfile):
        dialog = QFileDialog()
        final_paths = []
        if isfile:
            filepaths = dialog.getOpenFileNames(
                widget, 
                f'Select WADs',
                setting.get('qtGUI.default_folder', ''),
                f'WAD Files (*.wad.client)'
            )
            if len(filepaths[0]) > 0:
                final_paths += filepaths[0]
        else:
            dirpath = dialog.getExistingDirectory(
                widget,
                f'Select Folder',
                setting.get('qtGUI.default_folder', ''),
            )
            if dirpath != '':
                for root, dirs, files in os.walk(dirpath):
                    for file in files:
                        if file.endswith('.wad.client'):
                            final_paths.append(lepath.join(root, file))
        if len(final_paths) > 0:
            def wad_thrd():
                print('wad_tool: Start: Load WADs.')
                wads = []
                for wad_path in dict.fromkeys(final_paths):
                    try:
                        if wad_path not in qtwidgets.text_wad_paths:
                            wads.append((wad_path, pyRitoFile.wad.WAD().read(wad_path)))
                    except:
                        pass
                hashtables = hash_helper.Storage.read_hashes_for_wad(pyRitoFile.wad.WAD(
                    chunks=[chunk for _, wad in wads for chunk in wad.chunks]
                ))
                for wad_path, wad in wads:
                    wad.un_hash(hashtables)
                    qtwidgets.text_wad_paths.append(wad_path)
                    qtwidgets.text_chunk_hashes.extend(chunk.hash for chunk in wad.chunks)
                print('wad_tool: Finish: Load WADs.')
                wadchunk_text.setPlainText('\n'.join(qtwidgets.text_wad_paths), '\n'.join(qtwidgets.text_chunk_hashes))

            helper.SafeThread.start('wad_tool', wad_thrd)
    add_button.clicked.connect(lambda event: add_wads(True))
    scan_button.clicked.connect(lambda event: add_wads(False))
    # clear wads
    def clear_wads():
        qtwidgets.text_wad_paths = []
        qtwidgets.text_chunk_hashes = []
        wad_text.clear()
        chunk_text.clear()
        print('wad_tool: Finish: Clear WADs.')
    clear_button.clicked.connect(clear_wads)
    # filter    
    def filter_chunk(keywords):
        new_text_chunk_hashesh = []
        # Ignore letter case (QTextDocument.find below already does).
        keywords = [word for word in keywords.lower().split(' ') if word] or ['']
        for chunk_hash in qtwidgets.text_chunk_hashes:
            lowered = chunk_hash.lower()
            for word in keywords:
                if word in lowered:
                    new_text_chunk_hashesh.append(chunk_hash)
                    break
        chunk_text.setPlainText('\n'.join(new_text_chunk_hashesh))
        chunk_doc = chunk_text.document()
        ess = []        
        for word in keywords:
            text_cursor = chunk_doc.find(word, 0)
            if text_cursor.isNull():
                continue
            
            es = QTextEdit.ExtraSelection()
            es.cursor = text_cursor
            es.format.setForeground(qtwidgets.accent_brush)
            ess.append(es)
            while not text_cursor.isNull():
                text_cursor = chunk_doc.find(word, text_cursor.selectionEnd())
                es = QTextEdit.ExtraSelection()
                es.cursor = text_cursor
                es.format.setForeground(qtwidgets.accent_brush)
                ess.append(es)
        chunk_text.setExtraSelections(ess)
    filter_line.returnPressed.connect(lambda: filter_chunk(filter_line.text()))
    # bulk unpack
    def bulk_unpack():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            f'Select Output Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if dirpath != '':
            wad_paths = wad_text.toPlainText().split('\n')
            chunk_hashes = chunk_text.toPlainText().split('\n')
            if len(chunk_hashes) == 0:
                chunk_hashes = None
            if len(wad_paths) > 0:
                def bulk_unpack_thrd():
                    hashtables = wad_tool.read_hashtables(wad_paths)
                    wanted = None if chunk_hashes is None else set(chunk_hashes)
                    for wad_path in wad_paths:
                        wad_tool.unpack(wad_path, dirpath, hashtables, filter=wanted)
                    print(f'wad_tool: Finish: Unpack to {dirpath}')
                helper.SafeThread.start('wad_tool', bulk_unpack_thrd)
    unpack_button.clicked.connect(bulk_unpack)

    widget.setLayout(layout)

    # drag and drop
    def dnd_cmd(paths):
        wad_files = []
        wad_dirs = []
        for path in paths:
            if os.path.isdir(path):
                wad_dirs.append(path)
            else:
                if path.endswith('.wad.client'):
                    wad_files.append(path)
        
        def wad_thrd(): 
            # wad to dir
            if len(wad_files) > 0:
                hashtables = wad_tool.read_hashtables(wad_files)
                for wad_file in wad_files:
                    src = wad_file
                    dst = lepath.ext(src, '.wad.client', '.wad')
                    wad_tool.unpack(src, dst, hashtables)
                    print(f'wad_tool: Finish: Unpack {src}')
            # dir to wad
            if len(wad_dirs) > 0:
                for wad_dir in wad_dirs:
                    src = wad_dir
                    dst = src
                    if dst.endswith('.wad'):
                        dst += '.client'
                    else:
                        if not dst.endswith('.wad.client'):
                            dst += '.wad.client'
                    wad_tool.pack(src, dst)
                    print(f'wad_tool: Finish: Pack {src}')
        helper.SafeThread.start('wad_tool', wad_thrd)
    helper.link_dnd_cmd(widget, dnd_cmd)

def build_sborf(widget: QWidget):
    from .. import sborf
    layout = QVBoxLayout()
    # backup
    checkbox = QCheckBox()
    checkbox.setChecked(setting.get('sborf.backup', True))
    checkbox.setText('💿 Backup file')
    def backup_cmd():
        setting.set('sborf.backup', checkbox.isChecked())
        setting.save()
    checkbox.clicked.connect(backup_cmd)
    layout.addWidget(checkbox, alignment=Qt.AlignmentFlag.AlignLeft)
    # browse layout
    layout2 = QGridLayout()
    
    # your skin
    layout2.addWidget(QLabel('🐢 Your skin'), 0, 0)
    layout2.addWidget(QLabel('🐇 Riot skin'), 0, 2)

    def browse(line, title, file_type):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            title,
            setting.get('qtGUI.default_folder', ''),
            f'{file_type} Files (*.{file_type.lower()})'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            line.setText(final_path)

    # skl
    skl_line = QLineEdit()
    skl_line.setPlaceholderText('Require')
    layout2.addWidget(skl_line, 1, 0)
    button = QToolButton()
    button.setText('🦴 Browse SKL')    
    button.setMinimumWidth(300)
    button.clicked.connect(lambda event, line=skl_line: browse(line, 'Select SKL', 'SKL'))
    layout2.addWidget(button, 1, 1)
    riot_skl_line = QLineEdit()
    riot_skl_line.setPlaceholderText('Require')
    layout2.addWidget(riot_skl_line, 1, 2)
    button = QToolButton()
    button.setText('🦴 Browse Riot SKL')    
    button.setMinimumWidth(300)
    button.clicked.connect(lambda event, line=riot_skl_line: browse(line, 'Select Riot SKL', 'SKL'))
    layout2.addWidget(button, 1, 3)

    # skn
    skn_line = QLineEdit()
    skn_line.setPlaceholderText('Require if fix your skin')
    layout2.addWidget(skn_line, 2, 0)
    button = QToolButton()
    button.setText('🧊 Browse SKN')    
    button.setMinimumWidth(300)
    button.clicked.connect(lambda event, line=skn_line: browse(line, 'Select SKN', 'SKN'))
    layout2.addWidget(button, 2, 1)
    riot_skn_line = QLineEdit()
    riot_skn_line.setPlaceholderText('Leave empty if dont need')
    layout2.addWidget(riot_skn_line, 2, 2)
    button = QToolButton()
    button.setText('🧊 Browse Riot SKN') 
    button.setMinimumWidth(300)   
    button.clicked.connect(lambda event, line=riot_skn_line: browse(line, 'Select Riot SKN', 'SKN'))
    layout2.addWidget(button, 2, 3)

    # anm bin
    anm_bin_line = QLineEdit()
    anm_bin_line.setPlaceholderText('Require if adapt MaskData')
    layout2.addWidget(anm_bin_line, 3, 0)
    button = QToolButton()
    button.setText('📝 Browse Animation BIN')    
    button.setMinimumWidth(300)
    button.clicked.connect(lambda event, line=anm_bin_line: browse(line, 'Select Animation BIN', 'BIN'))
    layout2.addWidget(button, 3, 1)
    riot_anm_bin_line = QLineEdit()
    riot_anm_bin_line.setPlaceholderText('Require if adapt MaskData')
    layout2.addWidget(riot_anm_bin_line, 3, 2)
    button = QToolButton()
    button.setText('📝 Browse Riot Animation BIN')    
    button.setMinimumWidth(300)
    button.clicked.connect(lambda event, line=riot_anm_bin_line: browse(line, 'Select Riot Animation BIN', 'BIN'))
    layout2.addWidget(button, 3, 3)
    
    layout.addLayout(layout2)

    # funcs
    def require_riot_skl():
        if riot_skl_line.text().strip():
            return True
        QMessageBox.warning(
            widget,
            'Sborf: Missing input',
            'Riot SKL reference is required. Select the file before running this operation.'
        )
        riot_skl_line.setFocus()
        return False

    def run_skin_fix(dont_add_joint_back):
        if not require_riot_skl():
            return
        sborf.skin_fix(
            skl_line.text(),
            skn_line.text(),
            riot_skl_line.text(),
            riot_skn_line.text(),
            setting.get('sborf.backup', True),
            dont_add_joint_back
        )

    def run_maskdata_adapt():
        if not require_riot_skl():
            return
        sborf.maskdata_adapt(
            skl_line.text(),
            anm_bin_line.text(),
            riot_skl_line.text(),
            riot_anm_bin_line.text(),
            setting.get('sborf.backup', True),
        )

    button = QToolButton()
    button.setText('🐊 Fix your skin')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Sort your SKL joints based on the Riot SKL, fill removed riot joints back and move new custom joints to the end of list.
Sort SKN vertex influences base on the new order.
If selected riot SKN, sort SKN materials base on riot SKN.
Throw an exception if the total number of joints exceeds 256.
    """), alignment=Qt.AlignmentFlag.AlignLeft)
    button.clicked.connect(lambda event: run_skin_fix(False))

    button = QToolButton()
    button.setText('🐸 Fix your skin but do not add removed riot joint back')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Sort your custom SKL joints order similar to riot SKL and your new joints also moved to the end of list.
You may need to use custom animation BIN MaskData tho.
    """), alignment=Qt.AlignmentFlag.AlignLeft)
    button.clicked.connect(lambda event: run_skin_fix(True))

    button = QToolButton()
    button.setText('🦀 Adapt animation BIN MaskData')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Copy MaskData weight values from riot animation BIN to your custom animation BIN based on your SKL and the Riot SKL.
New custom joints will have weight set to 0.0.
    """), alignment=Qt.AlignmentFlag.AlignLeft)
    button.clicked.connect(lambda event: run_maskdata_adapt())
    layout.addStretch()
    widget.setLayout(layout)
def build_lemon3d(widget: QWidget):
    from ..lemon3d import lemon_maya
    from ..lemon3d.fbx_worker import fbx_to_skin, skin_to_fbx
    layout = QHBoxLayout()
    tab_widget = QTabWidget()
    tab_widget.setStyleSheet(qtwidgets.tab_stylesheet)
    qtwidgets.tab_widgets.append(tab_widget)

    # fbx
    tab1 = QWidget()
    layout2 = QVBoxLayout()
    
    def browse(line, title, file_type):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            title,
            setting.get('qtGUI.default_folder', ''),
            f'{file_type} Files (*.{file_type.lower()})'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            line.setText(final_path)

    def browse_dir(line, title):
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget, 
            title,
            setting.get('qtGUI.default_folder', '')
        )
        if dirpath != '':
            final_path = dirpath
            line.setText(final_path)
    # browse skin to fbx
    layout2.addWidget(QLabel('👽 SKIN to FBX'))
    layout3 = QGridLayout()
    skn_line = QLineEdit()
    layout3.addWidget(skn_line, 0, 0)
    button = QToolButton()
    button.setText('🧊 Select SKN')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=skn_line: browse(line, 'Select SKN', 'SKN'))
    layout3.addWidget(button, 0, 1)
    skl_line = QLineEdit()
    layout3.addWidget(skl_line, 1, 0)
    button = QToolButton()
    button.setText('🦴 Select SKL')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=skl_line: browse(line, 'Select SKL', 'SKL'))
    layout3.addWidget(button, 1, 1)
    anm_line = QLineEdit()
    layout3.addWidget(anm_line, 2, 0)
    button = QToolButton()
    button.setText('🎬 Select ANMs Folder')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=anm_line: browse_dir(line, 'Select ANMs Folder'))
    layout3.addWidget(button, 2, 1)
    layout2.addLayout(layout3)
    # to fbx
    layout3 = QHBoxLayout()
    button = QToolButton()
    button.setText('🚙 To FBX')
    layout3.addWidget(button)
    output_fbx = QLabel()
    skn_line.textChanged.connect(lambda event: output_fbx.setText(lepath.ext(event, '.skn', '.fbx')))
    layout3.addWidget(output_fbx)
    layout2.addLayout(layout3)
    def to_fbx():
        def lemon_thrd():
            skin_to_fbx(
                skl_line.text(), 
                skn_line.text(), 
                anm_line.text(),
                output_fbx.text()
            )
        helper.SafeThread.start('lemon_fbx', lemon_thrd)
    button.clicked.connect(to_fbx)

    layout2.addSpacing(30)

    # browse fbx to skin
    layout2.addWidget(QLabel('👻 FBX to SKIN'))
    layout3 = QGridLayout()
    fbx_line = QLineEdit()
    layout3.addWidget(fbx_line, 0, 0)
    button = QToolButton()
    button.setText('🌄 Select FBX')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=fbx_line: browse(line, 'Select FBX', 'FBX'))
    layout3.addWidget(button, 0, 1)
    layout2.addLayout(layout3)
    # to skin
    layout3 = QHBoxLayout()
    button = QToolButton()
    button.setText('🚗 To SKN + SKL + ANMs')
    layout3.addWidget(button)
    output_skn = QLabel()
    fbx_line.textChanged.connect(lambda event: output_skn.setText(lepath.ext(event, '.fbx', '.skn')))
    layout3.addWidget(output_skn)
    layout2.addLayout(layout3)
    def to_skin():
        def lemon_thrd():
            fbx_to_skin(
                fbx_line.text(), 
                lepath.ext(output_skn.text(), '.skn', '.skl'), 
                output_skn.text(),
                lepath.join(os.path.dirname(output_skn.text()), 'animations')
            )
        helper.SafeThread.start('lemon_fbx', lemon_thrd)
    button.clicked.connect(to_skin)

    layout2.addStretch()
    tab1.setLayout(layout2)
    tab_widget.addTab(tab1, '💦 fbx')


    # maya
    tab2 = QWidget()
    layout2 = QVBoxLayout()
    layout2.addWidget(QLabel("""
Maya recommend version: 2023+. 
Steps to install lemon3d maya:
    1. Please close maya before installing lemon3d.
    2. Click Install button below, select Documents/maya/<version> folder to install lemon3d.
    3. Open maya, on toolbar select Windows -> Settings/Preferences -> Plug-in Manager. 
    4. Tick Loaded/Auto Load on lemon3d.py inside Plug-in Manager panel.
Note: lemon3d is bundled with LtMAO. Keep the full application folder intact; do not delete or move the `src/LtMAO` package. 
      otherwise lemon3d need to reinstalled through below button again.                
"""))
    button = QToolButton()
    button.setText('🔌Install lemon3d for maya')
    def install_lemon3d_maya():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            f'Select Documents/maya/<version> Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if dirpath != '':
            lemon_maya.install_plugin(dirpath.replace('\\', '/'))
    button.clicked.connect(install_lemon3d_maya)
    layout2.addWidget(button)
    layout2.addStretch()
    tab2.setLayout(layout2)
    tab_widget.addTab(tab2, '🔥 maya')

    # save load tab_index
    tab_widget.setCurrentIndex(setting.get('qtGUI.lemon3d.tab_index', 0))
    def currentChanged(tab_index):
        setting.set('qtGUI.lemon3d.tab_index', tab_index)
        setting.save()
    tab_widget.currentChanged.connect(currentChanged)

    layout.addWidget(tab_widget, stretch=1)
    widget.setLayout(layout)

    # drag and drop 
    def dnd_tab1_cmd(paths):
        for path in paths:
            if path.endswith('.fbx'):
                fbx_line.setText(path)
            elif path.endswith('.skl'):
                skl_line.setText(path)
            elif path.endswith('.skn'):
                skn_line.setText(path)
            elif os.path.isdir(path):
                anm_line.setText(path)
    helper.link_dnd_cmd(tab1, dnd_tab1_cmd)

def build_troygrade(widget: QWidget):
    """Native Troygrade preview, BIN generation, and extraction page."""
    from pathlib import Path
    import os
    import re
    from .. import troygrade

    default_folder = setting.get("qtGUI.default_folder", "")
    dialog_folders = {"input": default_folder, "output": ""}

    layout = QVBoxLayout()
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)

    records = {}
    file_items = {}
    pending = []
    preview_state = {"running": False}
    extract_state = {"running": False}

    # Keep the source buttons together; the filter stays directly underneath.
    top = QVBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(4)
    source_buttons = QHBoxLayout()
    file_button = QToolButton()
    file_button.setText("📄 Select .TROYBIN")
    source_buttons.addWidget(file_button)
    folder_button = QToolButton()
    folder_button.setText("📁 Select Folder")
    source_buttons.addWidget(folder_button)
    clear_button = QToolButton()
    clear_button.setText("❌ Clear")
    source_buttons.addWidget(clear_button)
    source_buttons.addStretch()
    top.addLayout(source_buttons)
    file_search = QLineEdit()
    file_search.setPlaceholderText("🔎 Filter Troybins")
    file_search.setClearButtonEnabled(True)
    file_search.setMinimumWidth(220)
    file_search.setMaximumWidth(330)
    # Match Mandown's search field, including its frameless clear button.
    file_search.setStyleSheet(
        'QToolButton { background: transparent; border: none; padding: 0; margin: 0;'
        ' min-height: 0; max-height: 18px; }')
    top.addWidget(file_search, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addLayout(top)

    # Troybin list on the left, automatically generated previews on the right.
    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    file_list = QListWidget()
    file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    file_list.setAlternatingRowColors(True)
    file_list.setMinimumWidth(220)
    file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    splitter.addWidget(file_list)

    preview_tabs = QTabWidget()
    troy_edit = QPlainTextEdit()
    troy_edit.setReadOnly(True)
    troy_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    troy_edit.setPlaceholderText("Select a .TROYBIN to inspect its decoded .TROY data.")
    bin_edit = QPlainTextEdit()
    bin_edit.setReadOnly(True)
    bin_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    bin_edit.setPlaceholderText(
        "The BIN preview is generated automatically when Troybins are added."
    )
    preview_tabs.addTab(troy_edit, ".TROY Preview")
    preview_tabs.addTab(bin_edit, ".BIN Preview")
    # With only part of the tab box styled, Qt fills in the rest from Fusion,
    # which draws the unselected tab offset from the selected one, so the
    # buttons seemed to jump on every click. Define the whole box instead.
    preview_tabs.tabBar().setStyleSheet(
        "QTabBar::tab { border: none; margin: 0; padding: 0 14px;"
        " min-width: 120px; min-height: 30px;"
        " background-color: rgba(0, 0, 0, 127); }"
        "QTabBar::tab:selected { color: #ffffff;"
        f" background-color: {qtwidgets.accent_color}; }}"
    )
    splitter.addWidget(preview_tabs)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 3)
    layout.addWidget(splitter, 1)

    # Extraction is the only action: conversion already happened while loading.
    actions = QHBoxLayout()
    actions.addStretch()
    extract_button = QToolButton()
    extract_button.setText("Extract")
    extract_button.setEnabled(False)
    actions.addWidget(extract_button)
    extract_all_button = QToolButton()
    extract_all_button.setText("Extract All")
    extract_all_button.setEnabled(False)
    actions.addWidget(extract_all_button)
    layout.addLayout(actions)

    status = QLabel("Select .TROYBIN files or a folder, or drag files into this page.")
    status.setWordWrap(True)
    layout.addWidget(status)

    bridge = _TroygradeBridge(widget)

    def current_path():
        item = file_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_preview():
        path = current_path()
        data = records.get(path) if path else None
        troy_text = (data or {}).get("troy")
        if troy_text:
            # Compact integral floats for display only; keep the original text
            # for conversion so preview formatting never changes generated BINs.
            troy_text = re.sub(
                r"(?<![\w.])([+-]?\d+)\.0(?![\w.])", r"\1", troy_text
            )
        else:
            troy_text = (data or {}).get("error") or ""
        troy_edit.setPlainText(troy_text)
        bin_edit.setPlainText(
            (data or {}).get("bin") or (data or {}).get("bin_error") or ""
        )

    def update_extract_buttons():
        busy = (
            preview_state["running"]
            or bool(pending)
            or extract_state["running"]
        )
        ready = any(record.get("bin") is not None for record in records.values())
        enabled = ready and not busy
        extract_button.setEnabled(enabled)
        extract_all_button.setEnabled(enabled)

    def set_item_label(path, suffix=""):
        item = file_items.get(path)
        if item is not None:
            item.setText(os.path.basename(path) + suffix)

    def remove_item(path):
        item = file_items.pop(path, None)
        removed_row = file_list.row(item) if item is not None else None
        if item is not None:
            removed_item = file_list.takeItem(removed_row)
            del removed_item
        records.pop(path, None)
        pending[:] = [p for p in pending if p != path]
        if file_list.count() and file_list.currentRow() < 0:
            target_row = removed_row if removed_row is not None else 0
            target_row = min(max(target_row, 0), file_list.count() - 1)
            file_list.setCurrentRow(
                target_row, QItemSelectionModel.SelectionFlag.NoUpdate
            )
        refresh_preview()
        update_extract_buttons()
        if not records:
            status.setText("The Troybin list is empty.")
        else:
            status.setText(f"{len(records)} Troybin(s) in the list.")

    def add_item(path):
        item = QListWidgetItem(os.path.basename(path))
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(path)
        file_list.addItem(item)
        file_items[path] = item

    file_list.setItemDelegate(_TroybinListDelegate(file_list, remove_item))

    # Debounce typing like Mandown; match the displayed filename case-insensitively.
    file_filter_timer = QTimer(widget)
    file_filter_timer.setSingleShot(True)
    file_filter_timer.setInterval(200)

    def apply_file_filter():
        file_filter_timer.stop()
        words = file_search.text().lower().split()
        for row in range(file_list.count()):
            item = file_list.item(row)
            path = item.data(Qt.ItemDataRole.UserRole) or ""
            name = os.path.basename(path).lower()
            item.setHidden(bool(words) and not any(word in name for word in words))

    file_filter_timer.timeout.connect(apply_file_filter)
    file_search.textChanged.connect(lambda _text: file_filter_timer.start())
    file_search.returnPressed.connect(apply_file_filter)

    def start_preview_batch():
        if preview_state["running"] or not pending:
            return
        batch = list(pending)
        pending.clear()
        preview_state["running"] = True
        update_extract_buttons()

        def worker():
            for path in batch:
                preview = None
                try:
                    raw = Path(path).read_bytes()
                    preview = troygrade.decode_troybin(raw)
                    bin_preview = troygrade.convert_troy_text(
                        preview, os.path.basename(path)
                    )
                    bridge.preview_ready.emit(path, preview, bin_preview)
                except Exception as error:
                    bridge.preview_failed.emit(path, preview or "", str(error))

        started = helper.SafeThread.start(
            "troygrade-preview", worker,
            on_finished=lambda: bridge.preview_done.emit()
        )
        if not started:
            preview_state["running"] = False
            pending[:0] = batch
            update_extract_buttons()
            QTimer.singleShot(250, start_preview_batch)

    def add_paths(paths):
        found = []
        for raw_path in paths:
            path = os.path.abspath(raw_path)
            if os.path.isdir(path):
                for root, dirs, names in os.walk(path):
                    dirs.sort()
                    found.extend(
                        os.path.join(root, name)
                        for name in sorted(names)
                        if name.lower().endswith(".troybin")
                    )
            elif path.lower().endswith(".troybin") and os.path.isfile(path):
                found.append(path)

        added = []
        for path in sorted(set(found), key=str.casefold):
            path = os.path.abspath(path)
            if path in records:
                continue
            records[path] = {
                "troy": None,
                "bin": None,
                "error": None,
                "bin_error": None,
                "extract_error": None,
                "output_path": None,
            }
            add_item(path)
            pending.append(path)
            added.append(path)

        if added:
            apply_file_filter()
            # Every newly added batch opens on the decoded source preview,
            # even when the user had previously switched to the BIN tab.
            preview_tabs.setCurrentIndex(0)
            if file_list.currentItem() is None:
                first_row = file_list.count() - len(added)
                file_list.setCurrentRow(
                    first_row, QItemSelectionModel.SelectionFlag.NoUpdate
                )
            file_list.clearSelection()
            status.setText(
                f"Generating TROY and BIN previews for {len(added)} file(s)…"
            )
            start_preview_batch()
        elif not found:
            status.setText("No .troybin files found.")

    def choose_files():
        paths, _ = QFileDialog.getOpenFileNames(
            widget, "Select Troybin files",
            dialog_folders["input"] or default_folder,
            "Troybin Files (*.troybin)"
        )
        if paths:
            dialog_folders["input"] = os.path.dirname(paths[0])
            add_paths(paths)

    def choose_folder():
        path = QFileDialog.getExistingDirectory(
            widget, "Select Troybin folder",
            dialog_folders["input"] or default_folder
        )
        if path:
            dialog_folders["input"] = path
            add_paths([path])

    def clear_list():
        records.clear()
        file_items.clear()
        pending.clear()
        file_list.clear()
        troy_edit.clear()
        bin_edit.clear()
        update_extract_buttons()
        status.setText("Troybin list cleared.")

    def on_preview_ready(path, preview, bin_preview):
        record = records.get(path)
        if record is None:
            return
        record["troy"] = preview
        record["bin"] = bin_preview
        record["error"] = None
        record["bin_error"] = None
        if current_path() == path:
            refresh_preview()

    def on_preview_failed(path, preview, error):
        record = records.get(path)
        if record is None:
            return
        record["troy"] = preview or None
        record["error"] = None if preview else error
        record["bin"] = None
        record["bin_error"] = error
        set_item_label(path, "  [BIN error]" if preview else "  [read error]")
        if current_path() == path:
            refresh_preview()
        print(f"troygrade: Error preparing BIN preview for {path}: {error}")

    def on_preview_done():
        preview_state["running"] = False
        if pending:
            start_preview_batch()
            return
        loaded = sum(1 for record in records.values() if record.get("bin") is not None)
        failed = len(records) - loaded
        status.setText(
            f"BIN previews ready: {loaded} of {len(records)} Troybin(s); "
            f"{failed} failed."
        )
        update_extract_buttons()

    def start_extract(extract_all):
        if extract_state["running"]:
            return
        if preview_state["running"] or pending:
            status.setText("Troygrade is still preparing BIN previews.")
            return

        if extract_all:
            paths = [
                file_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(file_list.count())
            ]
        else:
            selected_items = file_list.selectedItems()
            if selected_items:
                paths = [
                    item.data(Qt.ItemDataRole.UserRole)
                    for item in selected_items
                ]
            else:
                path = current_path()
                paths = [path] if path else []

        paths = [path for path in paths if path in records]
        if not paths:
            status.setText("Select at least one Troybin first.")
            return

        ready = [
            (path, records[path].get("bin"))
            for path in paths
            if records[path].get("bin") is not None
        ]
        skipped = len(paths) - len(ready)
        if not ready:
            status.setText("None of the selected Troybins has a BIN preview ready.")
            return

        # Asked on every extraction. Like the other pages, the Default folder
        # setting wins; otherwise the dialog reopens where the last one ended.
        # Nothing is written to settings.json.
        output_dir = QFileDialog.getExistingDirectory(
            widget, "Select BIN output folder",
            setting.get("qtGUI.default_folder", "")
            or dialog_folders["output"] or dialog_folders["input"]
        )
        if not output_dir:
            return
        dialog_folders["output"] = output_dir

        source_dirs = [os.path.dirname(path) for path in paths]
        try:
            common_root = os.path.commonpath(source_dirs)
        except ValueError:
            common_root = None

        jobs = []
        for path, bin_preview in ready:
            relative_dir = (
                os.path.relpath(os.path.dirname(path), common_root)
                if common_root is not None else "."
            )
            target_dir = (
                os.path.join(output_dir, relative_dir)
                if relative_dir != "." else output_dir
            )
            target = troygrade.output_path_for(path, target_dir, "bin")
            jobs.append((path, bin_preview, target))

        extract_state["running"] = True
        update_extract_buttons()
        action_name = "Extract All" if extract_all else "Extract"
        status.setText(f"{action_name}: writing {len(jobs)} BIN file(s)…")

        def worker():
            succeeded = 0
            failed = skipped
            for path, bin_preview, target in jobs:
                try:
                    Path(target).parent.mkdir(parents=True, exist_ok=True)
                    Path(target).write_text(
                        bin_preview, encoding="utf-8", newline=""
                    )
                    bridge.extract_ready.emit(path, target)
                    succeeded += 1
                except Exception as error:
                    bridge.extract_failed.emit(path, str(error))
                    print(f"troygrade: Error extracting {path}: {error}")
                    failed += 1
            bridge.extract_done.emit(succeeded, failed)

        started = helper.SafeThread.start("troygrade-extract", worker)
        if not started:
            extract_state["running"] = False
            update_extract_buttons()
            status.setText("Another Troygrade extraction is already running.")

    def on_extract_ready(path, written_path):
        record = records.get(path)
        if record is None:
            return
        record["extract_error"] = None
        record["output_path"] = written_path
        set_item_label(path, "  [extracted]")
        if written_path:
            print(f"troygrade: Extracted {written_path}")

    def on_extract_failed(path, error):
        record = records.get(path)
        if record is None:
            return
        record["extract_error"] = error
        set_item_label(path, "  [extract error]")
        status.setText(f"Extraction failed: {os.path.basename(path)} — {error}")

    def on_extract_done(success, failed):
        extract_state["running"] = False
        update_extract_buttons()
        status.setText(f"Extract: {success} written, {failed} failed.")

    bridge.preview_ready.connect(on_preview_ready, Qt.ConnectionType.QueuedConnection)
    bridge.preview_failed.connect(on_preview_failed, Qt.ConnectionType.QueuedConnection)
    bridge.preview_done.connect(on_preview_done, Qt.ConnectionType.QueuedConnection)
    bridge.extract_ready.connect(on_extract_ready, Qt.ConnectionType.QueuedConnection)
    bridge.extract_failed.connect(on_extract_failed, Qt.ConnectionType.QueuedConnection)
    bridge.extract_done.connect(on_extract_done, Qt.ConnectionType.QueuedConnection)

    file_button.clicked.connect(choose_files)
    folder_button.clicked.connect(choose_folder)
    clear_button.clicked.connect(clear_list)
    extract_button.clicked.connect(lambda: start_extract(False))
    extract_all_button.clicked.connect(lambda: start_extract(True))
    file_list.currentItemChanged.connect(lambda current, previous: refresh_preview())

    helper.link_dnd_cmd(
        widget,
        lambda paths: add_paths([
            p for p in paths
            if os.path.isdir(p) or p.lower().endswith(".troybin")
        ])
    )
    widget.setLayout(layout)

def build_texsmart(widget: QWidget):
    from .. import texsmart

    layout = QVBoxLayout()

    def convert(isfile, title, input_type, func):
        dialog = QFileDialog()
        final_paths = []
        if isfile:
            filepaths = dialog.getOpenFileNames(
                widget, 
                f'Select {input_type}s',
                setting.get('qtGUI.default_folder', ''),
                f'{input_type} Files (*.{input_type})'
            )
            if len(filepaths[0]) > 0:
                final_paths += filepaths[0]
        else:
            dirpath = dialog.getExistingDirectory(
                widget,
                f'Select Folder',
                setting.get('qtGUI.default_folder', ''),
            )
            if dirpath != '':
                for root, dirs, files in os.walk(dirpath):
                    for file in files:
                        if file.endswith(f'.{input_type.lower()}'):
                            final_paths.append(lepath.join(root, file))
        final_path_count = len(final_paths)
        if  final_path_count > 0:
            def convert_thrd():
                print(f'texsmart: Start: {title}: {final_path_count} items.')
                for final_path in final_paths:
                    func(final_path)
                print(f'texsmart: Finish: {title}: {final_path_count} items.')
            helper.SafeThread.start('texsmart', convert_thrd)
        
    converters = [
        { 
            'title': 'DDS to PNG',
            'input_type': 'DDS',
            'icon': '🏞️',
            'func': lambda src: texsmart.dds2png(src)
        },
        { 
            'title': 'PNG to DDS',
            'input_type': 'PNG',
            'icon': '🌇',
            'func': lambda src: texsmart.png2dds(src)
        },
        { 
            'title': 'DDS to TEX',
            'input_type': 'DDS',
            'icon': '🏞️',
            'func': lambda src: texsmart.dds2tex(src)
        },
        { 
            'title': 'TEX to DDS',
            'input_type': 'TEX',
            'icon': '🌌',
            'func': lambda src: texsmart.tex2dds(src)
        },
        { 
            'title': 'Make 2x, 4x DDS',
            'input_type': 'DDS',
            'icon': '🏞️',
            'func': lambda src: texsmart.make2x4x(src)
        },
    ]

    for converter in converters:
        label = QLabel(converter['title'])
        layout.addWidget(label)

        layout2 = QHBoxLayout()
        file_button = QToolButton()
        file_button.setText(f"{converter['icon']} Select {converter['input_type']}")
        file_button.clicked.connect(lambda event, converter=converter: convert(True, converter['title'], converter['input_type'], converter['func']))
        layout2.addWidget(file_button)
        dir_button = QToolButton()
        dir_button.setText('📁 Select Folder')
        dir_button.clicked.connect(lambda event, converter=converter: convert(False, converter['title'], converter['input_type'], converter['func']))
        layout2.addWidget(dir_button)
        layout2.addStretch()
        layout.addLayout(layout2)

    # Mipmap stripping, placed directly below "Make 2x, 4x DDS".
    from .. import mipmap_stripper

    strip_label = QLabel('Strip Mipmaps')
    layout.addWidget(strip_label)

    strip_buttons = QHBoxLayout()

    def run_mipmap_strip(paths):
        if not paths:
            return

        def strip_thread():
            report = mipmap_stripper.strip_paths(paths)
            print(f"Ritoddstex: Strip all Mipmaps: {mipmap_stripper.format_summary(report)}")

        helper.SafeThread.start('mipmap_stripper', strip_thread)

    def select_strip_files(extension):
        dialog = QFileDialog()
        selection = dialog.getOpenFileNames(
            widget,
            f"Select {extension}",
            setting.get('qtGUI.default_folder', ''),
            f"{extension} Files (*.{extension.lower()} *.{extension.upper()})",
        )
        if selection[0]:
            run_mipmap_strip(selection[0])

    def select_strip_folder():
        dialog = QFileDialog()
        folder = dialog.getExistingDirectory(
            widget,
            'Select Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if folder:
            run_mipmap_strip([folder])

    select_tex_button = QToolButton()
    select_tex_button.setText('🌌 Select TEX')
    select_tex_button.clicked.connect(lambda event: select_strip_files('TEX'))
    strip_buttons.addWidget(select_tex_button)

    select_dds_button = QToolButton()
    select_dds_button.setText('🏞️ Select DDS')
    select_dds_button.clicked.connect(lambda event: select_strip_files('DDS'))
    strip_buttons.addWidget(select_dds_button)

    select_folder_button = QToolButton()
    select_folder_button.setText('📁 Select Folder')
    select_folder_button.clicked.connect(select_strip_folder)
    strip_buttons.addWidget(select_folder_button)

    strip_buttons.addStretch()
    layout.addLayout(strip_buttons)

    layout.addStretch()
    widget.setLayout(layout)

    # drag and drop
    def dnd_cmd(paths):
        dds_files = []
        tex_files = []
        for path in paths:
            if os.path.isdir(path):
                dds_files += lepath.walk(path, lambda f: f.endswith('.dds'))
                tex_files += lepath.walk(path, lambda f: f.endswith('.tex'))
            else:
                if path.endswith('.dds'):
                    dds_files.append(path)
                elif path.endswith('.tex'):
                    tex_files.append(path)
        def convert_thrd():
            # dds to tex
            dds_count = len(dds_files)
            if dds_count > 0:
                title, func = converters[2]['title'], converters[2]['func']
                print(f'texsmart: Start: {title}: {dds_count} items.')
                for dds_file in dds_files:
                    func(dds_file)
                print(f'texsmart: Finish: {title}: {dds_count} items.')
            # tex to dds
            tex_count = len(tex_files)
            if tex_count > 0:
                title, func = converters[3]['title'], converters[3]['func']
                print(f'texsmart: Start: {title}: {tex_count} items.')
                for tex_file in tex_files:
                    func(tex_file)
                print(f'texsmart: Finish: {title}: {tex_count} items.')
        helper.SafeThread.start('texsmart', convert_thrd)
    helper.link_dnd_cmd(widget, dnd_cmd)


def build_bnk_tool(widget: QWidget):
    from .. import bnk_tool
    bnk_tool.init()
    layout = QVBoxLayout()

    # browse layout
    layout2 = QGridLayout()
    # audio
    audio_line = QLineEdit()
    audio_line.setPlaceholderText('Require')
    layout2.addWidget(audio_line, 0, 0)
    button = QToolButton()
    button.setText('🔈 Select Audio BNK/WPK')    
    button.setMinimumWidth(260)
    def browse_audio(line):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            'Select Audio BNK/WPK',
            setting.get('qtGUI.default_folder', ''),
            f'BNK/WPK Files (*.bnk *.wpk)'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            line.setText(final_path)
    button.clicked.connect(lambda event, line=audio_line: browse_audio(line))
    layout2.addWidget(button, 0, 1)
    # event
    event_line = QLineEdit()
    event_line.setPlaceholderText('Require')
    layout2.addWidget(event_line, 1, 0)
    button = QToolButton()
    button.setText('📋 Select Events BNK')    
    button.setMinimumWidth(260)
    def browse_event(line):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            'Select Event BNK',
            setting.get('qtGUI.default_folder', ''),
            f'BNK Files (*.bnk)'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            line.setText(final_path)
    button.clicked.connect(lambda event, line=event_line: browse_event(line))
    layout2.addWidget(button, 1, 1)
    # bin
    bin_line = QLineEdit()
    layout2.addWidget(bin_line, 2, 0)
    button = QToolButton()
    button.setText('📝 Select BIN')    
    button.setMinimumWidth(260)
    def browse_bin(line):
        dialog = QFileDialog()
        filepath = dialog.getOpenFileName(
            widget, 
            'Select BIN',
            setting.get('qtGUI.default_folder', ''),
            f'BIN Files (*.bin)'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            line.setText(final_path)
    button.clicked.connect(lambda event, line=bin_line: browse_bin(line))
    layout2.addWidget(button, 2, 1)
    layout.addLayout(layout2)
    
    layout2 = QHBoxLayout()
    # treeview
    qtwidgets.inspector = None
    treeview = _ExpandableGroupHoverTreeView()
    treeview.setHeaderHidden(True)
    model = QStandardItemModel()
    treeview.setModel(model)
    treeview.setItemDelegate(_ExpandableGroupHoverDelegate(treeview))
    treeview.setSelectionMode(treeview.SelectionMode.ExtendedSelection)
    layout2.addWidget(treeview, stretch=1)
    # bind expand all, collapse all
    shortcut = QShortcut(QKeySequence('/'), treeview)
    shortcut.activated.connect(treeview.collapseAll)
    shortcut2 = QShortcut(QKeySequence('*'), treeview)
    shortcut2.activated.connect(treeview.expandAll)
    # actions
    layout3 = QVBoxLayout()
    
    button = QToolButton()
    button.setText('📻 Load')
    button.setMinimumWidth(230)
    def load_bnk():
        reply = QMessageBox.question(widget, 'U serious uwu?',
            "Loading new BNK will clear the loaded wem files.", QMessageBox.Yes | 
            QMessageBox.No, QMessageBox.No)

        if reply != QMessageBox.Yes:
            return
            
        # clear cache and release any previously loaded inspector
        model.clear()
        previous_inspector = qtwidgets.inspector
        qtwidgets.inspector = None
        bnk_tool.Inspector.cleanup(previous_inspector)
        reset_autoplay_values()
        # inspect
        qtwidgets.inspector = inspector = bnk_tool.Inspector(
            audio_path=audio_line.text(),
            events_path=event_line.text(),
            bin_path=bin_line.text(),
            volume=setting.get('bnk_tool.volume', 0.5)
        )
        inspector.unpack(inspector.get_cache_dir())
        
        # set root and expand
        root_item = QStandardItem('🔈 ' + audio_line.text())
        root_item.setEditable(False)
        model.appendRow(root_item)
        treeview.setExpanded(model.indexFromItem(root_item), True)

        # build treeview with audio_tree
        for event_id in inspector.bank_tree.events:
            bank_event = inspector.bank_tree.events[event_id]
            event_item = QStandardItem('📢 ' + str(event_id))
            event_item.setEditable(False)
            root_item.appendRow(event_item)
            for container_id in bank_event.containers:
                container = bank_event.containers[container_id]
                container_item = QStandardItem('📣 ' + str(container_id))
                container_item.setEditable(False)
                event_item.appendRow(container_item)
                for wem_id in container.wems:
                    wem_item = QStandardItem('🎵 ' + str(wem_id))
                    wem_item.setEditable(False)
                    wem_item.setData(True, _BNK_WEM_HOVER_ROLE)
                    container_item.appendRow(wem_item)
            
            for wem_id in bank_event.wems:
                wem_item = QStandardItem('🎵 ' + str(wem_id))
                wem_item.setEditable(False)
                wem_item.setData(True, _BNK_WEM_HOVER_ROLE)
                event_item.appendRow(wem_item)
        for wem_id in inspector.bank_tree.wems:
            wem_item = QStandardItem('🎵 ' + str(wem_id))
            wem_item.setEditable(False)
            wem_item.setData(True, _BNK_WEM_HOVER_ROLE)
            root_item.appendRow(wem_item)
    
    
    button.clicked.connect(load_bnk)
    layout3.addWidget(button)
    
    button = QToolButton()
    button.setText('❌ Clear')
    button.setMinimumWidth(230)
    def clear_bnk():
        reply = QMessageBox.question(widget, 'U serious uwu?',
            "U REALLY want to CLEAR the WEMS?!!!", QMessageBox.Yes | 
            QMessageBox.No, QMessageBox.No)

        if reply != QMessageBox.Yes:
            return
    
        model.clear()
        previous_inspector = qtwidgets.inspector
        qtwidgets.inspector = None
        bnk_tool.Inspector.cleanup(previous_inspector)
        reset_autoplay_values()
    button.clicked.connect(clear_bnk)
    layout3.addWidget(button)

    button = QToolButton()
    button.setText('💾 Save as')
    button.setMinimumWidth(230)
    def save_as():
        if qtwidgets.inspector == None:
            return
        dialog = QFileDialog()
        final_path = ''
        if qtwidgets.inspector.is_bnk:
            filepath = dialog.getSaveFileName(
                widget, 
                'Save Audio BNK as',
                setting.get('qtGUI.default_folder', ''),
                f'BNK (*.bnk)'
            )
            if len(filepath[0]) > 0:
                final_path = filepath[0]
        else:
            filepath = dialog.getSaveFileName(
                widget, 
                'Save Audio WPK as',
                setting.get('qtGUI.default_folder', ''),
                f'WPK (*.wpk)'
            )
            if len(filepath[0]) > 0:
                final_path = filepath[0]
        if final_path != '':
            def save_thrd():
                qtwidgets.inspector.pack(final_path)
                print(f'bnk_tool: Finish: Save Audio: {final_path}')

            helper.SafeThread.start('bnk_tool', save_thrd)
    button.clicked.connect(save_as)
    layout3.addWidget(button)

    button = QToolButton()
    button.setText('📤 Extract all sound')
    button.setMinimumWidth(230)
    def extract_bnk():
        if qtwidgets.inspector == None:
            return
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            f'Select Output Fantome Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if dirpath != '':
            def extract_thrd():
                qtwidgets.inspector.extract(dirpath)
                print(f'bnk_tool: Finish: Extract all sounds: {dirpath}')
            
            helper.SafeThread.start('bnk_tool', extract_thrd)
    button.clicked.connect(extract_bnk)
    layout3.addWidget(button)

    button = QToolButton()
    button.setText('🎶 Replace sound')
    button.setMinimumWidth(230)
    def replace_sound():
        if qtwidgets.inspector == None:
            return
        unique_select_wem_ids = []
        select_model = treeview.selectionModel()
        if select_model != None:
            select_index = select_model.selectedIndexes()
            if len(select_index) > 0:
                for index in select_index:
                    text = index.data()
                    if text.startswith('🎵'):
                        wem_id = text[2:]
                        if wem_id not in unique_select_wem_ids:
                            unique_select_wem_ids.append(wem_id)
        if len(unique_select_wem_ids) > 0:
            dialog = QFileDialog()
            final_paths = []
            filepath = dialog.getOpenFileNames(
                widget, 
                'Select WEM',
                setting.get('qtGUI.default_folder', ''),
                f'WEM Files (*.wem)'
            )
            if len(filepath[0]) > 0:
                final_paths = filepath[0]
                def replace_thrd():
                    wem_path_id = 0
                    wem_path_count = len(final_paths)
                    for wem_id in unique_select_wem_ids:
                        wem_id = int(wem_id)
                        qtwidgets.inspector.replace_wem(wem_id, final_paths[wem_path_id])
                        wem_path_id += 1
                        if wem_path_id == wem_path_count:
                            wem_path_id = 0
                    print(f'Done: bnk_tool: Replace wems: Successfully replace {len(unique_select_wem_ids)} selected wems with {wem_path_count} WEM files.')
                helper.SafeThread.start('bnk_tool', replace_thrd)
    button.clicked.connect(replace_sound)
    layout3.addWidget(button)

    button = QToolButton()
    button.setText('▶️ Play selected')
    button.setMinimumWidth(230)
    def play_selected():
        if qtwidgets.inspector == None:
            return
        select_model = treeview.selectionModel()
        if select_model != None:
            select_index = select_model.selectedIndexes()
            if len(select_index) > 0:
                text = select_index[-1].data()
                if text.startswith('🎵'):
                    wem_id = text[2:]
                    play_thrd = lambda: qtwidgets.inspector.play(wem_id, setting.get('bnk_tool.stop_previous', True))
                    helper.SafeThread.start(f'bnk_tool.play_{wem_id}_{time.time()}', play_thrd)
        treeview.selectionModel().selectedIndexes()[-1].data
    button.clicked.connect(play_selected)
    layout3.addWidget(button)

    button = QToolButton()
    button.setText('⏹️ Stop playing')
    button.setMinimumWidth(230)
    def stop_playing():
        if qtwidgets.inspector == None:
            return
        qtwidgets.inspector.stop()
    button.clicked.connect(stop_playing)
    layout3.addWidget(button)

    # Autoplay: play the selected wem once the selection has stayed put for a
    # moment. A new selection restarts the wait.
    autoplay_timer = QTimer(widget)
    autoplay_timer.setSingleShot(True)
    autoplay_timer.setInterval(250)
    def reset_autoplay_values():
        autoplay_timer.stop()
        qtwidgets.selected_wem_id = None
    def autoplay_selected():
        wem_id = qtwidgets.selected_wem_id
        if wem_id is None or qtwidgets.inspector is None:
            return
        if not setting.get('bnk_tool.auto_play', True):
            return
        stop_previous = setting.get('bnk_tool.stop_previous', True)
        helper.SafeThread.start(
            f'bnk_tool.autoplay_{wem_id}_{time.time()}',
            lambda: qtwidgets.inspector.play(wem_id, stop_previous)
        )
    autoplay_timer.timeout.connect(autoplay_selected)
    # autoplay checkbox
    auto_playcheckbox = QCheckBox()
    auto_playcheckbox.setChecked(setting.get('bnk_tool.auto_play', True))
    auto_playcheckbox.setText('🔁 Auto play')
    auto_playcheckbox.setMinimumWidth(230)
    def autoplay_checkbox_cmd():
        setting.set('bnk_tool.auto_play', auto_playcheckbox.isChecked())
        setting.save()
        if not auto_playcheckbox.isChecked():
            autoplay_timer.stop()
    auto_playcheckbox.clicked.connect(autoplay_checkbox_cmd)
    layout3.addWidget(auto_playcheckbox)
    # autoplay select cmd
    def autoplay_select_cmd(current, previous):
        if qtwidgets.inspector == None:
            return
        if setting.get('bnk_tool.auto_play', True) :
            text = current.data()
            if text != None and text.startswith('🎵'): 
                wem_id = text[2:]
                qtwidgets.selected_wem_id = wem_id
                autoplay_timer.start()
    treeview.selectionModel().currentChanged.connect(autoplay_select_cmd)
    qtwidgets.selected_wem_id = None

    # play one by one
    stopprev_checkbox = QCheckBox()
    stopprev_checkbox.setChecked(setting.get('bnk_tool.stop_previous', True))
    stopprev_checkbox.setText('⏭️ Stop previous sound')
    stopprev_checkbox.setMinimumWidth(230)
    def stopprev_checkbox_cmd():
        setting.set('bnk_tool.stop_previous', stopprev_checkbox.isChecked())
        setting.save()
    stopprev_checkbox.clicked.connect(stopprev_checkbox_cmd)
    layout3.addWidget(stopprev_checkbox)

    # volume
    volume_slider = QSlider()
    volume_slider.setObjectName('bnkToolVolumeSlider')
    volume_slider.setOrientation(Qt.Orientation.Horizontal)
    volume_slider.setRange(0, 100)
    volume_slider.setValue(int(setting.get('bnk_tool.volume', 0.5)*100))
    def volume_changed(value):
        volume_factor = float(value / 100)
        if qtwidgets.inspector != None:
            qtwidgets.inspector.volume = volume_factor
        setting.set('bnk_tool.volume', volume_factor)
        setting.save()
    volume_slider.valueChanged.connect(volume_changed)
    layout3.addWidget(volume_slider)
    
    layout3.addStretch()
    layout2.addLayout(layout3)
    
    layout.addLayout(layout2, stretch=1)
    widget.setLayout(layout)

    # drag and drop 
    def dnd_cmd(paths):
        for path in paths:
            if path.endswith('.bin'):
                bin_line.setText(path)
            elif path.endswith('_events.bnk'):
                event_line.setText(path)
            elif path.endswith('_audio.bnk'):
                audio_line.setText(path)
        # force wpk on audio even if there is already audio bnk
        for path in paths:
            if path.endswith('.wpk'):
                audio_line.setText(path)
    helper.link_dnd_cmd(widget, dnd_cmd)

def build_wiwawe(widget: QWidget):
    from .. import wiwawe
    wiwawe.init()
    layout = QVBoxLayout()
    # convert 
    def convert(isfile, title, input_type, func):
        dialog = QFileDialog()
        final_paths = []
        if isfile:
            filepaths = dialog.getOpenFileNames(
                widget, 
                f'Select {input_type}s',
                setting.get('qtGUI.default_folder', ''),
                f'{input_type} Files (*.{input_type})'
            )
            if len(filepaths[0]) > 0:
                final_paths += filepaths[0]
        else:
            dirpath = dialog.getExistingDirectory(
                widget,
                f'Select Folder',
                setting.get('qtGUI.default_folder', ''),
            )
            if dirpath != '':
                for root, dirs, files in os.walk(dirpath):
                    for file in files:
                        if file.endswith(f'.{input_type.lower()}'):
                            final_paths.append(lepath.join(root, file))
        final_path_count = len(final_paths)
        if  final_path_count > 0:
            def convert_thrd():
                print(f'wiwawe: Start: {title}: {final_path_count} items.')
                func(final_paths)
                print(f'wiwawe: Finish: {title}: {final_path_count} items.')
            helper.SafeThread.start('wiwawe', convert_thrd)
    converters = [
        { 
            'title': 'WAV to WEM',
            'input_type': 'WAV',
            'icon': '🎶',
            'func': lambda src: wiwawe.wav2wem(src)
        },
        { 
            'title': 'WEM to WAV',
            'input_type': 'WEM',
            'icon': '🎵',
            'func': lambda src: wiwawe.wem2wav(src)
        },
        { 
            'title': 'OGG to WEM',
            'input_type': 'OGG',
            'icon': '📀',
            'func': lambda src: wiwawe.ogg2wem(src)
        }
    ]
    for converter in converters:
        label = QLabel(converter['title'])
        layout.addWidget(label)
        layout2 = QHBoxLayout()
        file_button = QToolButton()
        file_button.setText(f"{converter['icon']} Select {converter['input_type']}")
        file_button.clicked.connect(lambda event, converter=converter: convert(True, converter['title'], converter['input_type'], converter['func']))
        layout2.addWidget(file_button)
        dir_button = QToolButton()
        dir_button.setText('📁 Select Folder')
        dir_button.clicked.connect(lambda event, converter=converter: convert(False, converter['title'], converter['input_type'], converter['func']))
        layout2.addWidget(dir_button)
        layout2.addStretch()
        layout.addLayout(layout2)
    layout.addStretch()
    widget.setLayout(layout)

    # drag and drop
    def dnd_cmd(paths):
        wav_files = []
        wem_files = []
        for path in paths:
            if os.path.isdir(path):
                wav_files += lepath.walk(path, lambda f: f.endswith('.wav'))
                wem_files += lepath.walk(path, lambda f: f.endswith('.wem'))
            else:
                if path.endswith('.wav'):
                    wav_files.append(path)
                elif path.endswith('.wem'):
                    wem_files.append(path)
        def convert_thrd():
            # wav to wem
            wav_count = len(wav_files)
            if wav_count > 0:
                title, func = converters[0]['title'], converters[0]['func']
                print(f'wiwawe: Start: {title}: {wav_count} items.')
                func(wav_files)
                print(f'wiwawe: Finish: {title}: {wav_count} items.')
            # wem to wav
            wem_count = len(wem_files)
            if wem_count > 0:
                title, func = converters[1]['title'], converters[1]['func']
                print(f'wiwawe: Start: {title}: {wem_count} items.')
                func(wem_files)
                print(f'wiwawe: Finish: {title}: {wem_count} items.')
        helper.SafeThread.start('wiwawe', convert_thrd)
    helper.link_dnd_cmd(widget, dnd_cmd)

def build_winLT(widget: QWidget):
    from .. import winLT, tex_thumbnail_provider
    layout = QVBoxLayout()

    # desktop shortcut
    layout2 = QHBoxLayout()
    desktop_button = QToolButton()
    desktop_button.setText('🖥️ Create desktop shortcut')
    desktop_button.clicked.connect(lambda: winLT.Shortcut.create_desktop(qtwidgets.theme_paths['appicon']))
    layout2.addWidget(desktop_button)
    layout2.addStretch()
    layout.addLayout(layout2)

    layout.addSpacing(30)
    
    # Context-menu option rows use embedded checkboxes. Expand their hit
    # area to the full widget so clicking anywhere across a row toggles it.
    class FullRowCheckBox(QCheckBox):
        def __init__(self, tree_widget, tree_item, text):
            super().__init__(text)
            self._tree_widget = tree_widget
            self._tree_item = tree_item

        def hitButton(self, pos):
            return self.rect().contains(pos)

        def enterEvent(self, event):
            self._tree_widget._set_winlt_hovered_checkbox(self)
            super().enterEvent(event)

        def leaveEvent(self, event):
            # The pointer may have moved into the tree's branch gutter. Resolve
            # the row there before deciding whether its highlight should vanish.
            self._tree_widget._sync_winlt_hover_from_cursor()
            super().leaveEvent(event)

    # contexts
    # treewidget
    def set_context_data(shell_id, command_id, value):
        winLT.Context.submenus[shell_id][command_id] = value
        setting.set(f'winLT.{shell_id}.{command_id}', value)
        setting.save()
    layout2 = QHBoxLayout()
    treewidget = _ExpandableGroupHoverTreeWidget()
    treewidget.setObjectName('winLTContextTree')
    treewidget.setItemDelegate(_ExpandableGroupHoverDelegate(treewidget))
    treewidget.setHeaderHidden(True)
    # Let hover feedback cover the whole available row, not only the label.
    treewidget.header().setStretchLastSection(True)
    treewidget.setMouseTracking(True)
    treewidget.viewport().setMouseTracking(True)
    # Context options are hover-driven; clicking a checkbox must not leave
    # either it or its expandable parent in a persistent selected state.
    treewidget.setSelectionMode(treewidget.SelectionMode.NoSelection)
    for shell_id in winLT.Context.submenus:
        shell_item = QTreeWidgetItem(treewidget)
        shell_item.setText(0, f'💬 {shell_id}')
        for command_id in winLT.Context.submenus[shell_id]:
            command_item = QTreeWidgetItem(shell_item)
            command_item.setText(0, '')
            checkbox = FullRowCheckBox(
                treewidget,
                command_item,
                f'🔧 {winLT.Context.commands[command_id]["desc"]}'
            )
            checkbox.setObjectName('winLTContextCheckBox')
            # Clicking a toggle must not leave a persistent focus highlight.
            checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            checkbox.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
            checkbox.setFixedHeight(30)
            checkbox_value = setting.get(f'winLT.{shell_id}.{command_id}', True)
            checkbox.setChecked(checkbox_value)
            winLT.Context.submenus[shell_id][command_id] = checkbox_value
            checkbox.clicked.connect(
                lambda value, shell_id=shell_id, command_id=command_id:
                    set_context_data(shell_id, command_id, value)
            )
            treewidget.setItemWidget(command_item, 0, checkbox)
    treewidget.expandAll()

    layout2.addWidget(treewidget)
    layout.addLayout(layout2, stretch=1)
    def set_explorer_contexts():
        try:
            winLT.Context.create_contexts(qtwidgets.theme_paths['appicon'])
        except Exception as error:
            print(f'winLT: Error: Could not set Explorer context menus: {error}')

    def remove_explorer_contexts():
        try:
            winLT.Context.remove_contexts()
        except Exception as error:
            print(f'winLT: Error: Could not remove Explorer context menus: {error}')

    # buttons
    layout2 = QHBoxLayout()
    set_button = QToolButton()
    set_button.setText('💬 Set explorer context')
    set_button.clicked.connect(set_explorer_contexts)
    layout2.addWidget(set_button)
    remove_button = QToolButton()
    remove_button.setText('❌ Remove explorer context')
    remove_button.clicked.connect(remove_explorer_contexts)
    layout2.addWidget(remove_button)

    # Windows Explorer .tex thumbnails.
    enable_thumbnail_button = QToolButton()
    enable_thumbnail_button.setText('✓ Enable TEX Thumbnails')
    enable_thumbnail_button.clicked.connect(
        lambda event: manage_thumbnail_provider(True)
    )
    layout2.addWidget(enable_thumbnail_button)

    disable_thumbnail_button = QToolButton()
    disable_thumbnail_button.setText('✕ Disable TEX Thumbnails')
    disable_thumbnail_button.clicked.connect(
        lambda event: manage_thumbnail_provider(False)
    )
    layout2.addWidget(disable_thumbnail_button)
    layout2.addStretch()
    layout.addLayout(layout2)

    thumbnail_busy = {'value': False}

    class ThumbnailOperationBridge(QObject):
        completed = Signal(str, bool, str)

        def __init__(self):
            super().__init__(widget)

        @Slot(str, bool, str)
        def apply_result(self, action, success, message):
            thumbnail_busy['value'] = False
            enable_thumbnail_button.setEnabled(True)
            disable_thumbnail_button.setEnabled(True)

            if success:
                print(f'tex_thumbnail_provider: {action}: {message}')
            else:
                print(f'tex_thumbnail_provider: Error: {action}: {message}')

    thumbnail_bridge = ThumbnailOperationBridge()
    thumbnail_bridge.completed.connect(thumbnail_bridge.apply_result)

    def manage_thumbnail_provider(enable):
        if thumbnail_busy['value']:
            return

        thumbnail_busy['value'] = True
        enable_thumbnail_button.setEnabled(False)
        disable_thumbnail_button.setEnabled(False)
        action = 'Enable' if enable else 'Disable'
        def manage_thumbnails_thread():
            try:
                message = (
                    tex_thumbnail_provider.enable()
                    if enable
                    else tex_thumbnail_provider.disable()
                )
                success = True
            except Exception as error:
                message = str(error)
                success = False

            thumbnail_bridge.completed.emit(action, success, message)

        helper.SafeThread.start('tex_thumbnail_provider', manage_thumbnails_thread)


    layout.addStretch()
    widget.setLayout(layout)
    

def build_logbox(widget: QWidget):
    layout = QVBoxLayout()
    qtwidgets.logbox = logbox = QPlainTextEdit()
    logbox.setReadOnly(True)
    logbox.setMaximumBlockCount(1000)
    layout.addWidget(logbox, stretch=1)
    widget.setLayout(layout)

def build_setting(widget: QWidget):
    layout = QVBoxLayout()

    # default folder
    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('🌳 Default folder ')
    def default_dir_cmd():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget,
            f'Select Folder',
            setting.get('qtGUI.default_folder', ''),
        )
        if dirpath == '':
            qtwidgets.default_dir_label.setText('Default path for all file/dir dialog.')
        else:
            qtwidgets.default_dir_label.setText(dirpath)
        setting.set('qtGUI.default_folder', dirpath)
        setting.save()
    button.clicked.connect(default_dir_cmd)
    layout2.addWidget(button)
    qtwidgets.default_dir_label = label = QLabel(setting.get('qtGUI.default_folder', 'Default path for all file/dir dialog.'))
    label.setStyleSheet('background-color: transparent')
    layout2.addWidget(label)
    layout2.addStretch()
    layout.addLayout(layout2)

    # minimize to system tray
    layout2 = QHBoxLayout()
    minimize_to_tray_checkbox = QCheckBox('Minimize to system tray')
    minimize_to_tray_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    minimize_to_tray_checkbox.setChecked(
        setting.get('qtGUI.minimize_to_tray', False)
    )

    def set_minimize_to_tray(enabled):
        setting.set('qtGUI.minimize_to_tray', enabled)
        setting.save()

    minimize_to_tray_checkbox.toggled.connect(set_minimize_to_tray)
    layout2.addWidget(minimize_to_tray_checkbox)
    layout2.addWidget(
        QLabel(
            'Use the title-bar minimize button to hide LtMAO in the system tray.'
        )
    )
    layout2.addStretch()
    layout.addLayout(layout2)

    # updates
    # These preferences are plain settings; do not import the updater and its
    # Git/network support just to construct the Settings page.
    layout2 = QHBoxLayout()
    check_updates_checkbox = QCheckBox('Check for updates')
    check_updates_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    check_updates_checkbox.setChecked(
        bool(setting.get('updater.check_updates', True))
    )

    def set_check_updates(enabled):
        setting.set('updater.check_updates', bool(enabled))
        setting.save()

    check_updates_checkbox.toggled.connect(set_check_updates)
    layout2.addWidget(check_updates_checkbox)
    layout2.addWidget(
        QLabel('Look for a new LtMAO version when it starts and offer to install it.')
    )
    layout2.addStretch()
    layout.addLayout(layout2)

    layout2 = QHBoxLayout()
    auto_update_checkbox = QCheckBox('Update automatically')
    auto_update_checkbox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    auto_update_checkbox.setChecked(
        bool(setting.get('updater.auto_update', False))
    )

    def set_auto_update(enabled):
        setting.set('updater.auto_update', bool(enabled))
        setting.save()

    auto_update_checkbox.toggled.connect(set_auto_update)
    layout2.addWidget(auto_update_checkbox)
    layout2.addWidget(
        QLabel('Download new versions on launch, then restart LtMAO automatically to install them.')
    )
    layout2.addStretch()
    layout.addLayout(layout2)

    # restart + update
    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('♻️ Restart LtMAO')
    def restart_cmd():
        # Ask before anything is started, not when the new LtMAO is running.
        with helper.closing() as ok:
            if ok:
                restart()

    def restart():
        from . import updater_ui
        from .. import relaunch
        if updater_ui.update_pending():
            # A downloaded update is waiting: its installer restarts LtMAO.
            updater_ui.install_and_quit()
            return

        root_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..')
        )
        launcher_file = os.path.join(root_dir, 'LtMAO.exe')
        pythonw_file = os.path.join(root_dir, 'cpy', 'pythonw.exe')
        gui_file = os.path.join(root_dir, 'src', 'gui.py')

        try:
            # Prefer the native host so restarts retain the LtMAO process name
            # and embedded application icon. Keep the Python fallback for
            # source-only installs where the launcher has not been built.
            command = (
                [launcher_file]
                if os.path.isfile(launcher_file)
                else [pythonw_file, gui_file]
            )
            # Not started directly: only one LtMAO can be open at a time.
            relaunch.after_exit(root_dir, command)
        except OSError as error:
            print(f'Restart LtMAO: Error: Could not launch: {error}')
            QMessageBox.warning(
                widget,
                'Restart failed',
                f'Could not start LtMAO:\n\n{error}\n\n'
                'The current instance will remain open.',
            )
            return

        # The new LtMAO starts as soon as this one has exited.
        qtwidgets.app.quit()
        
    button.clicked.connect(restart_cmd)
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('🔄 Check for updates')
    def check_for_updates():
        from . import updater_ui
        updater_ui.manual_check()
    button.clicked.connect(check_for_updates)
    layout2.addWidget(button)
    layout2.addStretch()
    layout.addLayout(layout2)
    
    layout.addStretch()
    widget.setLayout(layout)


