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
    QMessageBox,
)
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel, QPixmap, QMovie, QShortcut, QKeySequence
from PySide6.QtCore import Qt, QObject, Signal, QTimer


import os, os.path, time
from threading import Thread

from . import helper
from .. import (
    setting,
    lepath,
)

qtwidgets = None

class Control: 
    def __init__(self, name, page_id, build_command):
        self.name = name
        self.page_id = page_id
        self.widget: QToolButton = None
        self.content: QWidget = None
        self.build_command = build_command
        self.built = False
        
def on_page_id_changed(event, page_id):
    # Old settings can still point to pages removed from this version.
    if not any(c.page_id == page_id for c in all):
        page_id = all[0].page_id if all else 100

    for c in all:
        if c.page_id == page_id:
            # Construct expensive tool pages only when first opened.
            if not c.built:
                c.build_command(c.content)
                c.built = True
            c.content.setVisible(True)
            if c.page_id == 100:
                c.widget.setStyleSheet(f'background-color: {qtwidgets.accent_color};')
            else:
                c.widget.setChecked(True)
        else:
            c.content.setVisible(False)
            if c.page_id == 100:
                c.widget.setStyleSheet(f'QStatusBar {{ background-color: rgba(0, 0, 0, 127) }} QStatusBar:hover {{ background-color: {qtwidgets.accent_color}; }}')
            else:
                c.widget.setChecked(False)

    if setting.get('qtGUI.page_id', None) != page_id:
        setting.set('qtGUI.page_id', page_id)
        setting.save()

all = [
    Control('📖\nhash_helper', 1, lambda widget: build_hash_helper(widget)),
    Control('🎬\nmask_viewer', 2, lambda widget: build_mask_viewer(widget)),
    Control('🍑\nbumpath', 5, lambda widget: build_bumpath(widget)),
    Control('📦\nwad_tool', 6, lambda widget: build_wad_tool(widget)),
    Control('🛠️\nsborf', 7, lambda widget: build_sborf(widget)),
    Control('🍋\nlemon3d', 8, lambda widget: build_lemon3d(widget)),
    Control('🛣️\ntexsmart', 9, lambda widget: build_texsmart(widget)),
    Control('🔊\nbnk_tool', 10, lambda widget: build_bnk_tool(widget)),
    Control('📼\nwiwawe', 11, lambda widget: build_wiwawe(widget)),
    Control('♾️\ninfinityQT', 12, lambda widget: build_infinityQT(widget)),
    Control('🪟\nwinLT', 13, lambda widget: build_winLT(widget)),
]

def build_hash_helper(widget: QWidget):
    from .. import hash_helper, pyRitoFile

    layout = QVBoxLayout()

    # path hash + reset button
    def get_hash_size(hash_id):
        if hash_id == 0:
            return hash_helper.CDTBHashes.calculate_size()
        elif hash_id == 1:
            return hash_helper.ExtractedHashes.calculate_size()
        else:
            return hash_helper.CustomHashes.calculate_size()

    def get_hash_path(hash_id):
        if hash_id == 0:
            return setting.get('CDTBHashes.local_dir', hash_helper.CDTBHashes.local_dir)
        elif hash_id == 1:
            return setting.get('ExtractedHashes.local_dir', hash_helper.ExtractedHashes.local_dir)
        else:
            return setting.get('CustomHashes.local_dir', hash_helper.CustomHashes.local_dir)

    def set_hash_path(hash_id, label):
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
                hash_helper.CDTBHashes.local_dir = abspath
                setting.set('CDTBHashes.local_dir', abspath)
            elif hash_id == 1:
                if abspath in (abspath_cdtb, abspath_custom):
                    raise Exception(f'hash_helper: Error: Set hash path: {abspath} is already selected as another hash path. All hash paths must be different.')
                hash_helper.ExtractedHashes.local_dir = abspath
                setting.set('ExtractedHashes.local_dir', abspath)
            else:
                if abspath in (abspath_cdtb, abspath_extracted):
                    raise Exception(f'hash_helper: Error: Set hash path: {abspath} is already selected as another hash path. All hash paths must be different.')
                hash_helper.CustomHashes.local_dir = abspath
                setting.set('CustomHashes.local_dir', abspath)
            setting.save()
            label.setText(f'📖 {hash_name}: {get_hash_size(hash_id)}] {get_hash_path(hash_id)}')

    def open_hash_path(hash_id):
        if hash_id == 0:
            os.startfile(lepath.abs(hash_helper.CDTBHashes.local_dir))
        elif hash_id == 1:
            os.startfile(lepath.abs(hash_helper.ExtractedHashes.local_dir))
        else:
            os.startfile(lepath.abs(hash_helper.CustomHashes.local_dir))
    
    for hash_id, hash_name in enumerate(['CDTB', 'Extracted', 'Custom']):
        layout2 = QHBoxLayout()
        label = QLabel(f'📖 {hash_name}: [{get_hash_size(hash_id)}] {get_hash_path(hash_id)}')
        layout2.addWidget(label, stretch=8)
        button = QToolButton()
        button.setText('🛠️ Change')
        button.clicked.connect(lambda event, id=hash_id: set_hash_path(id, label))
        layout2.addWidget(button, stretch=1)
        button = QToolButton()
        button.setText('📂 Open')
        button.clicked.connect(lambda event, id=hash_id: open_hash_path(id))
        layout2.addWidget(button, stretch=1)
        layout.addLayout(layout2)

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
    from .. import hash_helper, mask_viewer, pyRitoFile
    layout = QVBoxLayout()
    
    # browse layout
    layout2 = QGridLayout()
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
    layout2.addWidget(skl_line, 0, 0)
    button = QToolButton()
    button.setText('🦴 Browse SKL')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=skl_line: browse(line, 'Select SKL', 'SKL'))
    layout2.addWidget(button, 0, 1)
    # bin
    anm_bin_line = QLineEdit()
    layout2.addWidget(anm_bin_line, 1, 0)
    button = QToolButton()
    button.setText('📝 Browse Animation BIN')    
    button.setMinimumWidth(260)
    button.clicked.connect(lambda event, line=anm_bin_line: browse(line, 'Select Animation BIN', 'BIN'))
    layout2.addWidget(button, 1, 1)
    layout.addLayout(layout2)

    # table init 
    table = QTableWidget()
    class WeightValidate(QItemDelegate):
        def createEditor(self, parent, option, index):
            w = QLineEdit(parent)
            w.setInputMask('0.000')
            return w
    weight_validate = WeightValidate()
    table.setItemDelegate(weight_validate)
    qtwidgets.mask_viewer_bin_file = None

    # action button
    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('🗿 Load')
    button.clicked.connect(lambda event: load_table(skl_line, anm_bin_line, table))
    layout2.addWidget(button)
    
    button = QToolButton()
    button.setText('❌ Clear')
    button.clicked.connect(lambda event: clear_table(table))
    layout2.addWidget(button)

    button = QToolButton()
    button.setText('💾 Save as')
    button.clicked.connect(lambda event: save_table(table))
    layout2.addWidget(button)

    layout2.addWidget(QLabel('💡 Correct weight value range: [0.000-1.000]'))
    layout2.addStretch()
    layout.addLayout(layout2)

    layout.addWidget(table, stretch=1)

    # action cmds
    def load_table(skl_line, anm_bin_line, table: QTableWidget):
        hash_helper.Storage.read_bin_hashes()
        skl_file = pyRitoFile.skl.SKL().read(skl_line.text())
        joint_names = [f'[{joint_id}] {joint.name}' for joint_id, joint in enumerate(skl_file.joints)]
        hash_helper.Storage.free_bin_hashes()
        qtwidgets.mask_viewer_bin_file = bin_file = pyRitoFile.bin.BIN().read(anm_bin_line.text())
        mask_data = mask_viewer.get_weights(bin_file)
        mask_names, weights = list(mask_data.keys()), list(mask_data.values())
        table.setRowCount(len(joint_names))
        table.setColumnCount(len(mask_names))
        table.setHorizontalHeaderLabels(mask_names)
        table.setVerticalHeaderLabels(joint_names)
        for j in range(table.columnCount()):
            for i in range(table.rowCount()):
                try:
                    weight = str(weights[j][i])
                except:
                    weight = '0.0'
                table.setItem(i, j, QTableWidgetItem(weight))
        print(f'mask_viewer: Finish: Load table: {anm_bin_line.text()}')

    def save_table(table: QTableWidget):
        dialog = QFileDialog()
        filepath = dialog.getSaveFileName(
            widget, 
            'Save Animation BIN as',
            setting.get('qtGUI.default_folder', ''),
            f'BIN Files (*.bin)'
        )
        if len(filepath[0]) > 0:
            final_path = filepath[0]
            mask_data = {}
            for j in range(table.columnCount()):
                mask_name = table.horizontalHeaderItem(j).text()
                weights = [float(table.item(i, j).text()) for i in range(table.rowCount())]
                mask_data[mask_name] = weights
            mask_viewer.set_weights(qtwidgets.mask_viewer_bin_file, mask_data)
            qtwidgets.mask_viewer_bin_file.write(final_path)
            print(f'mask_viewer: Finish: Save table: {final_path}')

    def clear_table(table: QTableWidget):
        qtwidgets.mask_viewer_bin_file = None
        table.clear()
        table.setRowCount(0)
        table.setColumnCount(0)
        print(f'mask_viewer: Finish: Clear table.')

    layout.addStretch()
    widget.setLayout(layout)

    # drag and drop 
    def dnd_cmd(paths):
        for path in paths:
            if path.endswith('.skl'):
                skl_line.setText(path)
            elif path.endswith('.bin'):
                anm_bin_line.setText(path)
    helper.link_dnd_cmd(widget, dnd_cmd)


def build_bumpath(widget: QWidget):
    from .. import bumpath
    layout = QVBoxLayout()
    
    # main layout
    layout2 = QHBoxLayout()
    layout.addLayout(layout2, stretch=99)

    # left layout
    layout3 = QVBoxLayout()
    layout2.addLayout(layout3, stretch=3)

    # top left layout
    layout4 = QVBoxLayout()
    layout3.addLayout(layout4, stretch=5)
    # source dirs
    dir_button = QToolButton()
    dir_button.setText('📁 Add Source Folders')
    layout4.addWidget(dir_button)
    # dir layout
    dir_widget = QWidget()
    dir_scrollarea = QScrollArea()
    dir_scrollarea.setWidget(dir_widget)
    dir_scrollarea.setWidgetResizable(True)
    dir_layout = QVBoxLayout()
    dir_layout.widgets = []
    dir_layout.addStretch()
    dir_widget.setLayout(dir_layout)
    layout4.addWidget(dir_scrollarea, stretch=1)

    # bot left layout
    layout5 = QVBoxLayout()
    layout3.addLayout(layout5, stretch=5)
    # source bins
    layout8 = QHBoxLayout()
    layout8.addWidget(QLabel('📝 Source BINs: '))
    search_line = QLineEdit()
    search_line.setPlaceholderText('🔎 Filter')
    def filter_cmd(text):
        for bin_widget in bin_layout.widgets:
            if text in bin_widget.text():
                bin_widget.setVisible(True)
            else:
                bin_widget.setVisible(False)
    search_line.textChanged.connect(filter_cmd)
    layout8.addWidget(search_line)
    layout5.addLayout(layout8)
    # bin layout
    bin_widget = QWidget()
    bin_scrollarea = QScrollArea()
    bin_scrollarea.setWidget(bin_widget)
    bin_scrollarea.setWidgetResizable(True)
    bin_layout = QVBoxLayout()
    bin_layout.widgets = []
    bin_layout.addStretch()
    bin_widget.setLayout(bin_layout)
    layout5.addWidget(bin_scrollarea, stretch=1)
    # right layout
    layout6 = QVBoxLayout()
    layout2.addLayout(layout6, stretch=7)
    # toggle
    layout9 = QHBoxLayout()
    layout9.addWidget(QLabel('🌳 Scanned Tree:'))
    layout9.addStretch()
    missing_checkbox = QCheckBox()
    missing_checkbox.setText('🔴 Show Missing Files Only')
    layout9.addWidget(missing_checkbox)
    layout6.addLayout(layout9)
    # scan tree
    treeview = QTreeView()
    treeview.setHeaderHidden(True)
    treeview.setSelectionMode(treeview.SelectionMode.ExtendedSelection)
    model = QStandardItemModel()
    treeview.setModel(model)
    layout6.addWidget(treeview, stretch=1)
    # bind expand all, collapse all
    shortcut = QShortcut(QKeySequence('/'), treeview)
    shortcut.activated.connect(treeview.collapseAll)
    shortcut2 = QShortcut(QKeySequence('*'), treeview)
    shortcut2.activated.connect(treeview.expandAll)

    # action layout
    layout7 = QHBoxLayout()
    reset_button = QToolButton()
    reset_button.setText('❌ Reset')
    reset_button.setMinimumWidth(130)
    layout7.addWidget(reset_button)
    ignore_checkbox = QCheckBox()
    ignore_checkbox.setText('🚫 Ignore Missing Files')
    ignore_checkbox.setChecked(setting.get('bumpath.ignore_missing', False))
    def ignore_cmd():
        setting.set('bumpath.ignore_missing', ignore_checkbox.isChecked())
        setting.save()
    ignore_checkbox.clicked.connect(ignore_cmd)
    layout7.addWidget(ignore_checkbox)
    combine_checkbox = QCheckBox()
    combine_checkbox.setText('🧬 Combine Linked BINs to Source BINs')
    combine_checkbox.setChecked(setting.get('bumpath.combine_linked', False))
    def combine_cmd():
        setting.set('bumpath.combine_linked', combine_checkbox.isChecked())
        setting.save()
    combine_checkbox.clicked.connect(combine_cmd)
    layout7.addWidget(combine_checkbox)
    layout7.addStretch()
    edit_line = QLineEdit()
    edit_line.setText('bum')
    layout7.addWidget(edit_line)
    edit_button = QToolButton()
    edit_button.setText('🔗 Apply Prefix')
    edit_button.setMinimumWidth(130)
    layout7.addWidget(edit_button)
    bum_button = QToolButton()
    bum_button.setText('🍑 Bum')
    bum_button.setMinimumWidth(130)
    layout7.addWidget(bum_button)
    layout.addLayout(layout7, stretch=1)

    # init
    qtwidgets.bum = bum = bumpath.Bum()

    # add source dir
    def select_source_dir():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget, 
            'Select Source Folder',
            setting.get('qtGUI.default_folder', '')
        )
        if dirpath != '':
            bum.add_source_dirs([dirpath])
            update_dir_layout()
            update_bin_layout()   
            update_scan_layout()
    dir_button.clicked.connect(lambda event: select_source_dir())

    def build_source_dir_widget(source_dir):
        source_dir_widget = QWidget()
        source_dir_layout = QHBoxLayout()
        up_button = QToolButton()
        up_button.setText('🔼')
        def up_cmd():
            cloned_source_dirs = list(bum.source_dirs)
            source_dir_id = cloned_source_dirs.index(source_dir)
            if source_dir_id > 0:
                cloned_source_dirs[source_dir_id], cloned_source_dirs[source_dir_id-1] = cloned_source_dirs[source_dir_id-1], cloned_source_dirs[source_dir_id] 
            reset_cmd()
            bum.add_source_dirs(cloned_source_dirs)
            update_dir_layout()
            update_bin_layout()   
            update_scan_layout()
        up_button.clicked.connect(up_cmd)
        source_dir_layout.addWidget(up_button)
        down_button = QToolButton()
        down_button.setText('🔽')
        def down_cmd():
            cloned_source_dirs = list(bum.source_dirs)
            source_dir_id = cloned_source_dirs.index(source_dir)
            if source_dir_id < len(cloned_source_dirs)-1:
                cloned_source_dirs[source_dir_id], cloned_source_dirs[source_dir_id+1] = cloned_source_dirs[source_dir_id+1], cloned_source_dirs[source_dir_id] 
            reset_cmd()
            bum.add_source_dirs(cloned_source_dirs)
            update_dir_layout()
            update_bin_layout()   
            update_scan_layout()
        down_button.clicked.connect(down_cmd)
        source_dir_layout.addWidget(down_button)
        source_dir_layout.addWidget(QLabel(source_dir))
        source_dir_widget.setLayout(source_dir_layout)
        dir_layout.insertWidget(dir_layout.count()-1, source_dir_widget)
        dir_layout.widgets.append(source_dir_widget)

    # update dir layout
    def update_dir_layout():
        for dir_layout_widget in dir_layout.widgets:
            dir_layout_widget.setParent(None)
        dir_layout.widgets = []
        for source_dir in bum.source_dirs:
            build_source_dir_widget(source_dir)

    def build_source_bin_widget(unify_path):
        def checkbox_cmd(unify_path, source_bin_widget):
            bum.source_bins[unify_path] = source_bin_widget.isChecked()
            update_scan_layout()
        source_bin_widget = QCheckBox()
        source_bin_widget.setText(bum.source_files[unify_path][1])
        source_bin_widget.setChecked(bum.source_bins[unify_path])
        source_bin_widget.clicked.connect(lambda event: checkbox_cmd(unify_path, source_bin_widget))
        bin_layout.insertWidget(bin_layout.count()-1, source_bin_widget)
        bin_layout.widgets.append(source_bin_widget)

    # update bin layout
    def update_bin_layout():
        for bin_layout_widget in bin_layout.widgets:
            bin_layout_widget.setParent(None)
        bin_layout.widgets = []
        for unify_path in bum.source_bins:
            build_source_bin_widget(unify_path)

        # apply filter
        filter_cmd(search_line.text())

    # update scan layout
    def update_scan_layout():
        model.clear()
        if any(bum.source_bins.values()):
            bum.scan()
            for entry_hash in bum.scanned_tree:
                if len(bum.scanned_tree[entry_hash]) > 0:
                    entry_name = bum.entry_name[entry_hash]
                    entry_item = QStandardItem(f'🎟️ {entry_hash} 🎫 {entry_name}: 🔗 {bum.entry_prefix[entry_hash]}')
                    entry_item.setEditable(False)
                    for unify_file in bum.scanned_tree[entry_hash]:
                        existed, path = bum.scanned_tree[entry_hash][unify_file]
                        path_item = QStandardItem(f'{"🟢" if existed else "🔴"} {path}')
                        path_item.setEditable(False)
                        entry_item.appendRow(path_item)
                    model.appendRow(entry_item)
                    treeview.setExpanded(model.indexFromItem(entry_item), True)
    
    # missing checkbox
    def missing_checkbox_cmd():
        if missing_checkbox.isChecked():
            for i in range(model.rowCount()):
                entry = model.item(i)
                for j in range(entry.rowCount()):
                    path = entry.child(j)
                    if '🔴' not in path.text():
                        treeview.setRowHidden(j, model.indexFromItem(entry), True)
        else:
            for i in range(model.rowCount()):
                entry = model.item(i)
                for j in range(entry.rowCount()):
                    treeview.setRowHidden(j, model.indexFromItem(entry), False)
    missing_checkbox.clicked.connect(missing_checkbox_cmd)

    # reset
    def reset_cmd():
        qtwidgets.bum.reset()
        for dir_layout_widget in dir_layout.widgets:
            dir_layout_widget.setParent(None)
        dir_layout.widgets = []
        for bin_layout_widget in bin_layout.widgets:
            bin_layout_widget.setParent(None)
        bin_layout.widgets = []
        model.clear()
    reset_button.clicked.connect(reset_cmd)

    # edit
    def edit_cmd():
        prefix = edit_line.text()
        if prefix == '':
            raise Exception(f'bumpath: Error: Set prefix: Prefix can not be empty.')
        select_model = treeview.selectionModel()
        if select_model != None:
            select_index = select_model.selectedIndexes()
            if len(select_index) > 0:
                for index in select_index:
                    text = index.data()
                    if text.startswith('🎟️'):
                        entry_hash = text.split(' 🎫 ')[0].replace('🎟️ ', '')
                        if bum.entry_prefix[entry_hash] == 'Uneditable':
                            continue
                        entry_name = bum.entry_name[entry_hash]
                        bum.entry_prefix[entry_hash] = prefix
                        entry_item = model.itemFromIndex(index)
                        entry_item.setText(f'🎟️ {entry_hash} 🎫 {entry_name}: 🔗 {bum.entry_prefix[entry_hash]}')
    edit_button.clicked.connect(edit_cmd)

    # bum
    def bum_cmd():
        dialog = QFileDialog()
        dirpath = dialog.getExistingDirectory(
            widget, 
            'Select Output Folder',
            setting.get('qtGUI.default_folder', '')
        )
        if dirpath != '':
            def bum_thrd(): 
                bum.bum(dirpath, setting.get('bumpath.ignore_missing', False), setting.get('bumpath.combine_linked', False))
            helper.SafeThread.start('bumpath', bum_thrd)
            
    bum_button.clicked.connect(bum_cmd)

    widget.setLayout(layout)

    # drag and drop 
    def dnd_cmd(paths):
        dir_paths = [path for path in paths if os.path.isdir(path)]
        bum.add_source_dirs(dir_paths)
        update_dir_layout()
        update_bin_layout()   
        update_scan_layout()
    helper.link_dnd_cmd(widget, dnd_cmd)
    
def build_wad_tool(widget: QWidget):
    from .. import hash_helper, pyRitoFile, wad_tool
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
                hash_helper.Storage.read_wad_hashes()
                src = filepath[0]
                dst = lepath.ext(src, '.wad.client', '.wad')
                wad_tool.unpack(src, dst, hash_helper.Storage.hashtables)
                print(f'wad_tool: Finish: Unpack {src}')
                hash_helper.Storage.free_wad_hashes()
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
                hash_helper.Storage.read_wad_hashes()
                for wad_path in final_paths:
                    try:
                        if wad_path not in qtwidgets.text_wad_paths:
                            wad = pyRitoFile.wad.WAD().read(wad_path)
                            wad.un_hash(hash_helper.Storage.hashtables)
                            qtwidgets.text_wad_paths.append(wad_path)
                            qtwidgets.text_chunk_hashes.extend(chunk.hash for chunk in wad.chunks)
                    except:
                        pass
                hash_helper.Storage.free_wad_hashes()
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
        keywords = keywords.split(' ')
        for chunk_hash in qtwidgets.text_chunk_hashes:
            for word in keywords:
                if word in chunk_hash:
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
                    hash_helper.Storage.read_wad_hashes()
                    for wad_path in wad_paths:
                        wad_tool.unpack(wad_path, dirpath, hash_helper.Storage.hashtables, filter=chunk_hashes)
                    hash_helper.Storage.free_wad_hashes()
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
                hash_helper.Storage.read_wad_hashes()
                for wad_file in wad_files:
                    src = wad_file
                    dst = lepath.ext(src, '.wad.client', '.wad')
                    wad_tool.unpack(src, dst, hash_helper.Storage.hashtables)
                    print(f'wad_tool: Finish: Unpack {src}')
                hash_helper.Storage.free_wad_hashes()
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
    layout2.addWidget(QLabel('🐇 Rito skin'), 0, 2)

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
    button = QToolButton()
    button.setText('🐊 Fix your skin')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Sort your SKL joints base on riot SKL, fill removed riot joints back and move new custom joints to the end of list.
Sort SKN vertex influences base on the new order.
If selected riot SKN, sort SKN materials base on riot SKN.
Throw exception if total joints = your SKL joints + removed joints > 256.',
    """), alignment=Qt.AlignmentFlag.AlignLeft) 
    button.clicked.connect(
        lambda event: sborf.skin_fix(
            skl_line.text(),
            skn_line.text(),
            riot_skl_line.text(),
            riot_skn_line.text(),
            setting.get('sborf.backup', True),
            False
        )
    )

    button = QToolButton()
    button.setText('🐸 Fix your skin but do not add removed riot joint back')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Sort your custom SKL joints order similar to riot SKL and your new joints also moved to the end of list.
You may need to use custom animation BIN MaskData tho.
    """), alignment=Qt.AlignmentFlag.AlignLeft) 
    button.clicked.connect(
        lambda event: sborf.skin_fix(
            skl_line.text(),
            skn_line.text(),
            riot_skl_line.text(),
            riot_skn_line.text(),
            setting.get('sborf.backup', True),
            True
        )
    )

    button = QToolButton()
    button.setText('🦀 Adapt animation BIN MaskData')
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(QLabel("""
Copy MaskData weight values from riot animation BIN to your custom animation BIN base on your SKL+riot SKL.
New custom joints will have weight set to 0.0.
    """), alignment=Qt.AlignmentFlag.AlignLeft) 
    button.clicked.connect(
        lambda event: sborf.maskdata_adapt(
            skl_line.text(),
            anm_bin_line.text(),
            riot_skl_line.text(),
            riot_anm_bin_line.text(),
            setting.get('sborf.backup', True),
        )
    )
    layout.addStretch()
    widget.setLayout(layout)

def build_lemon3d(widget: QWidget):
    from ..lemon3d import lemon_fbx, lemon_maya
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
            lemon_fbx.skin_to_fbx(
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
            lemon_fbx.fbx_to_skin(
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
Note: lemon3d is part of LtMAO so do not delete/move LtMAO, 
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

def build_texsmart(widget: QWidget): 
    from .. import texsmart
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

    layout = QVBoxLayout()
    for converter in converters:
        label = QLabel(converter['title'])
        layout.addWidget(label)

        layout2 = QHBoxLayout()
        file_button = QToolButton()
        file_button.setText(f'{converter["icon"]} Select {converter['input_type']}')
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
    treeview = QTreeView()
    treeview.setHeaderHidden(True)
    model = QStandardItemModel()
    treeview.setModel(model)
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
            
        # clear cache
        model.clear()
        if qtwidgets.inspector != None:
            qtwidgets.inspector.stop()
            qtwidgets.inspector.port.terminate()
        bnk_tool.Inspector.reset_cache()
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
                    container_item.appendRow(wem_item)
            
            for wem_id in bank_event.wems:
                wem_item = QStandardItem('🎵 ' + str(wem_id))
                wem_item.setEditable(False)
                event_item.appendRow(wem_item)
        for wem_id in inspector.bank_tree.wems:
            wem_item = QStandardItem('🎵 ' + str(wem_id))
            wem_item.setEditable(False)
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
        if qtwidgets.inspector != None:
            qtwidgets.inspector.stop()
            qtwidgets.inspector.port.terminate()
        bnk_tool.Inspector.reset_cache()
        qtwidgets.inspector = None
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

    # explain:
    # when we select wem, dont play sound
    # enter selecting state with 1 sec delay, refresh 1 sec every new select
    # if after 1 sec delay of selecting, nothing new selected, play the sound
    # this is very complicated so we need a whole background thread for autoplay
    def reset_autoplay_values():
        qtwidgets.selected_wem_id = None
        qtwidgets.is_selecting = False
        qtwidgets.select_cd = 0.0
    # autoplay thread  
    def autoplay_thread():
        fixed_delta_time = 0.0166
        while setting.get('bnk_tool.auto_play', True):
            if qtwidgets.inspector != None:
                if qtwidgets.is_selecting:
                    if qtwidgets.select_cd >= 0.0:
                        qtwidgets.select_cd -= fixed_delta_time
                    if qtwidgets.select_cd < 0.0:
                        if qtwidgets.selected_wem_id != None:
                            helper.SafeThread.start(
                                f'{qtwidgets.selected_wem_id}{qtwidgets.select_cd}{time.time}',
                                lambda: qtwidgets.inspector.play(qtwidgets.selected_wem_id, setting.get('bnk_tool.stop_previous', True))
                            )
                        qtwidgets.select_cd = 0.0
                        qtwidgets.is_selecting = False
            time.sleep(fixed_delta_time)
    # autoplay checkbox
    auto_playcheckbox = QCheckBox()
    auto_playcheckbox.setChecked(setting.get('bnk_tool.auto_play', True))
    auto_playcheckbox.setText('🔁 Auto play')
    auto_playcheckbox.setMinimumWidth(230)
    def autoplay_checkbox_cmd():
        setting.set('bnk_tool.auto_play', auto_playcheckbox.isChecked())
        setting.save()
        if setting.get('bnk_tool.auto_play', True):
            helper.SafeThread.start('bnk_tool.auto_play', autoplay_thread)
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
                qtwidgets.is_selecting = True
                qtwidgets.select_cd = 0.25
                qtwidgets.selected_wem_id = wem_id
    treeview.selectionModel().currentChanged.connect(autoplay_select_cmd)
    # start the autoplay event
    reset_autoplay_values()
    if setting.get('bnk_tool.auto_play', True):
        helper.SafeThread.start('bnk_tool.auto_play', autoplay_thread)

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
        file_button.setText(f'{converter["icon"]} Select {converter['input_type']}')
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
    from .. import winLT
    layout = QVBoxLayout()

    # shortcuts
    layout2 = QHBoxLayout()
    desktop_button = QToolButton()
    desktop_button.setText('🖥️ Create desktop shortcut')
    desktop_button.clicked.connect(lambda: winLT.Shortcut.create_desktop(qtwidgets.theme_paths['appicon']))
    layout2.addWidget(desktop_button)
    launch_button = QToolButton()
    launch_button.setText('🚀 Create launch shortcut')
    launch_button.clicked.connect(lambda: winLT.Shortcut.create_launch(qtwidgets.theme_paths['appicon']))
    layout2.addWidget(launch_button)
    layout2.addStretch()
    layout.addLayout(layout2)

    layout.addSpacing(30)
    
    # contexts
    # treewidget
    def set_context_data(shell_id, command_id, value):
        winLT.Context.submenus[shell_id][command_id] = value
        setting.set(f'winLT.{shell_id}.{command_id}', value)
        setting.save()
    layout2 = QHBoxLayout()
    treewidget = QTreeWidget()
    treewidget.setHeaderHidden(True)
    treewidget.setSelectionMode(treewidget.SelectionMode.SingleSelection)
    for shell_id in winLT.Context.submenus:
        shell_item = QTreeWidgetItem(treewidget)
        shell_item.setText(0, f'💬 {shell_id}')
        for command_id in winLT.Context.submenus[shell_id]:
            command_item = QTreeWidgetItem(shell_item)
            command_item.setText(0, '')
            checkbox = QCheckBox(f'🔧 {winLT.Context.commands[command_id]["desc"]}')
            checkbox_value = setting.get(f'winLT.{shell_id}.{command_id}', True)
            checkbox.setChecked(checkbox_value)
            winLT.Context.submenus[shell_id][command_id] = checkbox_value
            checkbox.clicked.connect(lambda value, shell_id=shell_id, command_id=command_id: set_context_data(shell_id, command_id, value))
            treewidget.setItemWidget(command_item, 0, checkbox)
    treewidget.expandAll()

    layout2.addWidget(treewidget)
    layout.addLayout(layout2, stretch=1)
    # Relay completion from the UAC-elevated helper back into the GUI log.
    def watch_elevated_context_result(status_file):
        if not status_file:
            return

        timers = getattr(qtwidgets, 'winlt_status_timers', [])
        timer = QTimer(widget)
        timer.setInterval(250)
        started = time.monotonic()

        def finish_timer():
            timer.stop()
            if timer in timers:
                timers.remove(timer)
            timer.deleteLater()

        def check_result():
            if os.path.isfile(status_file):
                try:
                    with open(status_file, 'r', encoding='utf-8') as source:
                        message = source.read().strip()
                    os.remove(status_file)
                except Exception as error:
                    message = f'winLT: Error: Could not read Explorer context result: {error}'
                finish_timer()
                if message:
                    print(message)
            elif time.monotonic() - started > 120:
                finish_timer()
                print('winLT: Error: Timed out waiting for the elevated Explorer-context operation.')

        timer.timeout.connect(check_result)
        timers.append(timer)
        qtwidgets.winlt_status_timers = timers
        timer.start()

    def set_explorer_contexts():
        winLT.Context.pending_status_file = None
        winLT.Context.request_create_contexts(qtwidgets.theme_paths['appicon'])
        watch_elevated_context_result(winLT.Context.pending_status_file)

    def remove_explorer_contexts():
        winLT.Context.pending_status_file = None
        winLT.Context.request_remove_contexts()
        watch_elevated_context_result(winLT.Context.pending_status_file)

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
    layout2.addStretch()
    layout.addLayout(layout2)

    layout.addStretch()
    widget.setLayout(layout)
    
def build_infinityQT(widget: QWidget):
    from .. import infinityQT
    infinityQT.init()
    layout = QVBoxLayout()

    # main tab widget
    tab_widget = QTabWidget()
    tab_widget.setStyleSheet(qtwidgets.tab_stylesheet)
    qtwidgets.tab_widgets.append(tab_widget)
    tab_widget.setTabsClosable(True)
    layout.addWidget(tab_widget)
    
    # first tab, cant be closed
    tab_widget.addTab(QLabel('Drag and drop files in here.\n(you can not close this page).', alignment=Qt.AlignmentFlag.AlignLeading), 'Main')
    def remove_cmd(index):
        if index != 0:
            tab_widget.removeTab(index)
    tab_widget.tabCloseRequested.connect(remove_cmd)
    # drag and drop 
    def dnd_cmd(paths):
        tabs = infinityQT.build_tabs(paths)
        for title, twidget in tabs:
            if twidget != None:
                tab_widget.addTab(twidget, title)    
                tab_widget.setCurrentWidget(twidget)
    helper.link_dnd_cmd(widget, dnd_cmd)
    widget.setLayout(layout)

def build_logbox(widget: QWidget):
    layout = QVBoxLayout()
    qtwidgets.logbox = logbox = QPlainTextEdit()
    logbox.setReadOnly(True)
    logbox.setMaximumBlockCount(1000)
    layout.addWidget(logbox, stretch=1)
    widget.setLayout(layout)

def build_changelog(widget: QWidget):
    layout = QVBoxLayout()
    qtwidgets.changelog = changelog = QPlainTextEdit()
    changelog.setReadOnly(True)
    changelog.setPlainText(getattr(qtwidgets, 'changelog_text', ''))
    layout.addWidget(changelog, stretch=1)
    widget.setLayout(layout)

def build_setting(widget: QWidget):
    layout = QVBoxLayout()

    # The default theme is fixed; only its background animation is configurable.
    layout2 = QHBoxLayout()

    checkbox = QCheckBox()
    checkbox.setText('🎞️ Animated background')
    checkbox.setChecked(setting.get('qtGUI.animated_background', True))
    def animated_background_cmd():
        setting.set('qtGUI.animated_background', checkbox.isChecked())
        setting.save()
        if setting.get('qtGUI.animated_background', True):
            qtwidgets.background_widget.setMovie(QMovie(qtwidgets.theme_paths['background']))
            qtwidgets.background_widget.setScaledContents(True)
            qtwidgets.background_widget.movie().start()
        else:
            qtwidgets.background_widget.setPixmap(QPixmap(qtwidgets.theme_paths['background']))
            qtwidgets.background_widget.setScaledContents(True)
    checkbox.clicked.connect(animated_background_cmd)
    layout2.addWidget(checkbox)

    layout2.addStretch()
    layout.addLayout(layout2)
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
    # restart + update + support
    layout2 = QHBoxLayout()
    button = QToolButton()
    button.setText('♻️ Restart LtMAO')
    def restart_cmd():
        print(f'Start: Restart LtMAO')
        os.system(lepath.join(lepath.abs(os.path.curdir),'start.bat'))
        qtwidgets.app.quit()
        
    button.clicked.connect(restart_cmd)
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('🛠️ Redownload LtMAO')
    def redownload_ltmao():
        def redownload_thrd():
            def to_human(size): 
                return str(size >> ((max(size.bit_length()-1, 0)//10)*10)) + ["", " KB", " MB", " GB", " TB", " PB", " EB"][max(size.bit_length()-1, 0)//10]
            
            import requests
            local_file = './LtMAO-ritobin-update.zip'
            remote_file = 'https://codeload.github.com/BACKSTAB44/LtMAO/zip/refs/heads/ritobin-update'
            # GET request
            get = requests.get(remote_file, stream=True)
            get.raise_for_status()
            # download update
            bytes_downloaded = 0
            chunk_size = 1024**2
            bytes_downloaded_log = 0
            bytes_downloaded_log_limit = 1024**2
            with open(local_file, 'wb') as f:
                for chunk in get.iter_content(chunk_size):
                    chunk_length = len(chunk)
                    bytes_downloaded += chunk_length
                    f.write(chunk)
                    bytes_downloaded_log += chunk_length
                    if bytes_downloaded_log > bytes_downloaded_log_limit:
                        print(
                            f'update_ltmao: Downloading: {remote_file}: {to_human(bytes_downloaded)}')
                        bytes_downloaded_log = 0
            print(f'update_ltmao: Finish: Download: {local_file}')
            # extract update
            import zipfile
            with zipfile.ZipFile(local_file, 'r') as zip:
                for zipinfo in zip.infolist():
                    zipinfo.filename = zipinfo.filename.replace('LtMAO-ritobin-update/', '')
                    try:
                        zip.extract(zipinfo, '.')
                    except Exception as e:
                        filename = zipinfo.filename
                        print(f'update_ltmao: Error but ignored: Extract: {filename}: {e}')
            # remove update file
            os.remove(local_file)
            # restat ltmao
            print(f'update_ltmao: Restart is require for updates to take effect.')

        helper.SafeThread.start('update_ltmao', redownload_thrd)
    button.clicked.connect(redownload_ltmao)
    layout2.addWidget(button)
    button = QToolButton()
    button.setText('🤝 Support me')
    def support_cmd():
        import webbrowser
        webbrowser.open('https://paypal.me/tarngaina')
    button.clicked.connect(support_cmd)
    layout2.addWidget(button)
    layout2.addStretch()
    layout.addLayout(layout2)
    
    layout.addStretch()
    widget.setLayout(layout)


