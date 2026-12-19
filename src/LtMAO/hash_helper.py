try: 
    import requests
except: 
    print('Warning: hash_helper failed to import requests.')
import os, os.path, json, traceback, threading
from . import lepath, pyRitoFile, setting

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HASH_ROOT = os.path.join(ROOT_DIR, 'pref', 'hashes')

def get_hash_separator(filename):
    # space separator in hashes txt
    # use this to skip using split()
    return 16 if filename in WAD_HASHES else 8


def to_human(size): return str(size >> ((max(size.bit_length()-1, 0)//10)*10)) + \
    ["", " KB", " MB", " GB", " TB", " PB",
        " EB"][max(size.bit_length()-1, 0)//10]

class Bin_Hashes(dict):
    def __getitem__(self, key):
        if key in self.keys():
            return super().__getitem__(key)
        else:
            super().__setitem__(key, pyRitoFile.bin.BINHasher.raw_to_hex(key))
            return super().__getitem__(key)


BIN_HASHES = (
    'hashes.binentries.txt',
    'hashes.binhashes.txt',
    'hashes.bintypes.txt',
    'hashes.binfields.txt'
)
WAD_HASHES = (
    'hashes.game.txt',
    'hashes.lcu.txt',
)
ALL_HASHES = BIN_HASHES + WAD_HASHES

class Storage:
    hashtables = {key: {} for key in ALL_HASHES}
    _loaded_signatures = {}
    bin_hashes = Bin_Hashes()

    def read_all_hashes(): CustomHashes.read_all_hashes()
    def read_wad_hashes(): CustomHashes.read_wad_hashes()
    def read_bin_hashes(): CustomHashes.read_bin_hashes()
    def free_all_hashes(): CustomHashes.free_all_hashes()
    def free_wad_hashes(): CustomHashes.free_wad_hashes()
    def free_bin_hashes(): CustomHashes.free_bin_hashes()


class CDTBHashes:
    # for syncing CDTB hashes
    local_dir = os.path.join(HASH_ROOT, 'cdtb_hashes')

    def local_file(filename):
        return f'{CDTBHashes.local_dir}/{filename}'

    def remote_file(filename):
        # return f'https://raw.githubusercontent.com/CommunityDragon/CDTB/master/cdragontoolbox/{filename}'
        return f'https://raw.communitydragon.org/data/hashes/lol/{filename}'
    
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(CDTBHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)

    etag_path = f'{local_dir}/etag.json'
    ETAG = {}

    @staticmethod
    def sync_hashes(*filenames):
        def sync_hash(filename):
            try:
                local_file = CDTBHashes.local_file(filename)
                remote_file = CDTBHashes.remote_file(filename)
                # GET request
                get = requests.get(remote_file, stream=True, timeout=(10, 60))
                get.raise_for_status()
                # get etag and compare, new etag = sync
                etag_local = CDTBHashes.ETAG.get(filename, None)
                etag_remote = get.headers['ETag']
                if etag_local == None or etag_local != etag_remote or not os.path.exists(local_file):
                    # Download atomically; preserve the previous table on failure.
                    os.makedirs(os.path.dirname(local_file), exist_ok=True)
                    temp_file = local_file + '.download.tmp'
                    # download file
                    bytes_downloaded = 0
                    chunk_size = 1024**2
                    bytes_downloaded_log = 0
                    bytes_downloaded_log_limit = 1024**2
                    with open(temp_file, 'wb') as f:
                        for chunk in get.iter_content(chunk_size):
                            chunk_length = len(chunk)
                            bytes_downloaded += chunk_length
                            f.write(chunk)
                            bytes_downloaded_log += chunk_length
                            if bytes_downloaded_log > bytes_downloaded_log_limit:
                                print(f'hash_helper: Downloading: {remote_file}: {to_human(bytes_downloaded)}')
                                bytes_downloaded_log = 0
                    os.replace(temp_file, local_file)
                    CDTBHashes.ETAG[filename] = etag_remote
                get.close()
                print(f'hash_helper: Finish: Sync hash: {local_file}')
            except Exception as e:
                print(f'hash_helper: Error: Sync hash: {filename}: {e}')
                print(traceback.format_exc())
            
        threads = [
            threading.Thread(
                target = lambda f=filename: sync_hash(f),
                daemon = True
            )
            for filename in filenames
        ]                   
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        print(f'hash_helper: Finish: Sync all hashes.')

    @staticmethod
    def sync_all():
        # read etags
        CDTBHashes.ETAG = {}
        if os.path.exists(CDTBHashes.etag_path):
            with open(CDTBHashes.etag_path, 'r', encoding='utf-8') as f:
                CDTBHashes.ETAG = json.load(f)
        CDTBHashes.sync_hashes(*ALL_HASHES)
        # write etags
        with open(CDTBHashes.etag_path, 'w+', encoding='utf-8') as f:
            json.dump(CDTBHashes.ETAG, f, indent=4, ensure_ascii=False)


class ExtractedHashes:
    # extracted hash
    local_dir = os.path.join(HASH_ROOT, 'extracted_hashes')

    def local_file(filename): 
        return f'{ExtractedHashes.local_dir}/{filename}'

    @staticmethod
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(ExtractedHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)
    
    @staticmethod
    def clear_extract_hashes(*filenames):
        for filename in filenames:
            eh_file = ExtractedHashes.local_file(filename)
            if os.path.exists(eh_file):
                os.remove(lepath.abs(eh_file))
        print('hash_helper: Finish: Clear Extract Hashes.')
    
    @staticmethod
    def extract(*file_paths):
        wad_hash = pyRitoFile.wad.WADHasher.raw_to_hex
        start_game_path = [
            'assets/', 
            'clientstates/',
            'data/',
            'levels/',
            'maps/',
            'uiautoatlas/',
            'ux/'
        ]

        hashtables = {
            'hashes.binentries.txt': {},
            'hashes.binhashes.txt': {},
            'hashes.game.txt': {}
        }
        def extract_skn(path, raw=False):
            try:
                # extract submesh hash <-> submesh name
                skn = pyRitoFile.skn.SKN().read(path, raw)
                for submesh in skn.submeshes:
                    hashtables['hashes.binhashes.txt'][submesh.bin_hash] = submesh.name
            except Exception as e:
                print(f'hash_helper: Error: {e}')
                print(traceback.format_exc())
                

        def extract_skl(path, raw=False):
            try:
                # extract joint hash <-> joint name
                skl = pyRitoFile.skl.SKL().read(path, raw)
                for joint in skl.joints:
                    hashtables['hashes.binhashes.txt'][joint.bin_hash] = joint.name
            except Exception as e:
                print(f'hash_helper: Error: {e}')
                print(traceback.format_exc())

        def extract_bin(path, raw=False):
            def extract_file_value(value, value_type):
                if value_type == pyRitoFile.bin.BINType.STRING:
                    value = value.lower()
                    if any(value.startswith(prefix) for prefix in start_game_path):
                        hashtables['hashes.game.txt'][wad_hash(
                            value)] = value
                        if value.endswith('.dds'):
                            temp = value.split('/')
                            basename = temp[-1]
                            dirname = '/'.join(temp[:-1])
                            value2x = f'{dirname}/2x_{basename}'
                            value4x = f'{dirname}/4x_{basename}'
                            hashtables['hashes.game.txt'][wad_hash(
                                value2x)] = value2x
                            hashtables['hashes.game.txt'][wad_hash(
                                value4x)] = value4x
                        elif value.endswith('.bin'):
                            valuepy = lepath.ext(value, '.bin', '.py')
                            hashtables['hashes.game.txt'][wad_hash(valuepy)] = valuepy
                elif value_type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
                    for v in value.data:
                        extract_file_value(v, value_type)
                elif value_type in (pyRitoFile.bin.BINType.EMBED, pyRitoFile.bin.BINType.POINTER):
                    if value.data != None:
                        for f in value.data:
                            extract_file_field(f)

            def extract_file_field(field):
                if field.type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
                    for v in field.data:
                        extract_file_value(v, field.value_type)
                elif field.type in (pyRitoFile.bin.BINType.EMBED, pyRitoFile.bin.BINType.POINTER):
                    if field.data != None:
                        for f in field.data:
                            extract_file_field(f)
                elif field.type == pyRitoFile.bin.BINType.MAP:
                    for key, value in field.data.items():
                        extract_file_value(key, field.key_type)
                        extract_file_value(value, field.value_type)
                elif field.type == pyRitoFile.bin.BINType.OPTION and field.value_type == pyRitoFile.bin.BINType.STRING:
                    if field.data != None:
                        extract_file_value(field.data, field.value_type)
                else:
                    extract_file_value(field.data, field.type)

            try:
                bin = pyRitoFile.bin.BIN().read(path, raw)
                # extract VfxSystemDefinitionData <-> particlePath
                VfxSystemDefinitionDatas = bin.get_items(lambda entry: entry.type == Storage.bin_hashes['VfxSystemDefinitionData'])
                for VfxSystemDefinitionData in VfxSystemDefinitionDatas:
                    particlePaths = VfxSystemDefinitionData.get_items(lambda field: field.hash == Storage.bin_hashes['particlePath'])
                    if len(particlePaths) > 0:
                        hashtables['hashes.binentries.txt'][VfxSystemDefinitionData.hash] = particlePaths[0].data
                # extract StaticMaterialDef <-> name
                StaticMaterialDefs = bin.get_items(lambda entry: entry.type == Storage.bin_hashes['StaticMaterialDef'])
                for StaticMaterialDef in StaticMaterialDefs:
                    names = StaticMaterialDef.get_items(lambda field: field.hash == Storage.bin_hashes['name'])
                    if len(names) > 0:
                        material_name = names[0].data
                        # A 64-bit Hash is one-way; do not store its hex value as if it
                        # were a recovered material path in hashes.binentries.txt.
                        is_wide_hash = (
                            isinstance(material_name, str)
                            and pyRitoFile.bin.BINHasher.is_hash(material_name)
                            and len(material_name) == 16
                        )
                        if not is_wide_hash:
                            hashtables['hashes.binentries.txt'][StaticMaterialDef.hash] = material_name
                # extract file hashes
                for entry in bin.entries:
                    for field in entry.data:
                        extract_file_field(field)
                for link in bin.links:
                    extract_file_value(link, pyRitoFile.bin.BINType.STRING)
            except Exception as e:
                print(f'hash_helper: Error: {e}')
                print(traceback.format_exc())
                
        def extract_wad(path):
            wad = pyRitoFile.wad.WAD().read(path)
            with pyRitoFile.stream.BytesStream.reader(path) as bs:
                for chunk in wad.chunks:
                    chunk.read_data(bs)
                    if chunk.extension == 'skn':
                        extract_skn(chunk.data, raw=True)
                    elif chunk.extension == 'skl':
                        extract_skl(chunk.data, raw=True)
                    elif chunk.extension == 'bin':
                        extract_bin(chunk.data, raw=True)
                    chunk.free_data()
            

        # extract hashes base on file types
        for file_path in file_paths:
            if file_path.endswith('.wad.client'):
                extract_wad(file_path)
            elif file_path.endswith('.skn'):
                extract_skn(file_path)
            elif file_path.endswith('.skl'):
                extract_skl(file_path)
            elif file_path.endswith('.bin'):
                extract_bin(file_path)
        # write out hashes txt
        for filename, hashtable in hashtables.items():
            local_file = ExtractedHashes.local_file(filename)
            sep = get_hash_separator(filename)
            # Merge prior extracted mappings, then remove hashes already
            # provided by CDTB or the user's custom store.
            existing_extracted = CustomHashes._read_table(local_file, filename)
            hashtable.update(existing_extracted)
            cdtb_table = CustomHashes._read_table(
                CDTBHashes.local_file(filename), filename
            )
            custom_table = CustomHashes._read_table(
                CustomHashes.local_file(filename), filename
            )
            blocked_hashes = set(cdtb_table) | set(custom_table)
            before_filter = len(hashtable)
            hashtable = {
                key: value for key, value in hashtable.items()
                if key and value and key not in blocked_hashes
            }
            skipped_known = before_filter - len(hashtable)
            os.makedirs(os.path.dirname(local_file), exist_ok=True)
            with open(local_file, 'w', encoding='utf-8', newline='\n') as f:
                f.writelines(
                    f'{key} {value}\n'
                    for key, value in sorted(
                        hashtable.items(), key=lambda item: item[1]
                    )
                )
            print(
                f'hash_helper: Finish: Extract: {local_file}: '
                f'{len(hashtable)} stored, {skipped_known} already in CDTB/custom.'
            )
            Storage._loaded_signatures.pop(filename, None)


class CustomHashes:
    # User-maintained mappings only; runtime lookup layers all three stores.
    local_dir = os.path.join(HASH_ROOT, 'custom_hashes')

    def local_file(filename): 
        return f'{CustomHashes.local_dir}/{filename}'
    
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(CustomHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)

    @staticmethod
    def _read_table(path, filename):
        table = {}
        if not os.path.isfile(path):
            return table
        sep = get_hash_separator(filename)
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.rstrip('\r\n')
                if len(line) <= sep:
                    continue
                key, value = line[:sep], line[sep + 1:]
                if key and value:
                    table[key] = value
        return table

    @staticmethod
    def read_hashes(*filenames):
        # Layered lookup order: CDTB < extracted < custom. Never rewrite sources.
        sources = (CDTBHashes.local_dir, ExtractedHashes.local_dir, CustomHashes.local_dir)
        for filename in filenames:
            paths = [lepath.join(directory, filename) for directory in sources]
            signature_parts = []
            for path in paths:
                try:
                    stat = os.stat(path)
                    signature_parts.append((stat.st_mtime_ns, stat.st_size, getattr(stat, 'st_ino', 0)))
                except FileNotFoundError:
                    signature_parts.append(None)
            signature = tuple(signature_parts)
            if Storage._loaded_signatures.get(filename) == signature:
                continue
            merged = {}
            for path in paths:
                merged.update(CustomHashes._read_table(path, filename))
            Storage.hashtables[filename] = merged
            Storage._loaded_signatures[filename] = signature

    @staticmethod
    def read_custom_hashes(*filenames):
        # Load only the custom layer before adding/editing user mappings.
        for filename in filenames:
            Storage.hashtables[filename] = CustomHashes._read_table(
                CustomHashes.local_file(filename), filename
            )
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    @staticmethod
    def add_hashes(filename, entries):
        """Add only unique user-owned hashes to the custom store."""
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        local_file = CustomHashes.local_file(filename)
        cdtb_table = CustomHashes._read_table(
            CDTBHashes.local_file(filename), filename
        )
        extracted_table = CustomHashes._read_table(
            ExtractedHashes.local_file(filename), filename
        )
        custom_table = CustomHashes._read_table(local_file, filename)
        blocked_hashes = set(cdtb_table) | set(extracted_table)

        # Remove old merged rows left by versions that combined the stores.
        polluted_custom = {key for key in custom_table if key in blocked_hashes}
        custom_table = {
            key: value for key, value in custom_table.items()
            if key not in blocked_hashes
        }

        added = updated = skipped_known = skipped_custom = 0
        for key, value in entries:
            if not key or not value:
                continue
            if key in blocked_hashes:
                skipped_known += 1
                continue
            previous = custom_table.get(key)
            if previous is None:
                custom_table[key] = value
                added += 1
            elif previous == value:
                skipped_custom += 1
            else:
                custom_table[key] = value
                updated += 1

        if custom_table:
            temporary_file = local_file + '.tmp'
            with open(temporary_file, 'w', encoding='utf-8', newline='\n') as f:
                f.writelines(
                    f'{key} {value}\n'
                    for key, value in sorted(
                        custom_table.items(), key=lambda item: item[1]
                    )
                )
            os.replace(temporary_file, local_file)
        elif os.path.exists(local_file):
            os.remove(local_file)

        Storage._loaded_signatures.pop(filename, None)
        Storage.hashtables[filename] = {}
        return {
            'added': added,
            'updated': updated,
            'skipped_known': skipped_known,
            'skipped_custom': skipped_custom,
            'removed_pollution': len(polluted_custom),
            'path': os.path.abspath(local_file),
            'exists': os.path.isfile(local_file),
            'stored': len(custom_table),
        }

    def write_hashes(*filenames):
        # Persist only the user-maintained custom layer.
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        for filename in filenames:
            local_file = CustomHashes.local_file(filename)
            with open(local_file, 'w', encoding='utf-8', newline='\n') as f:
                f.writelines(
                    f'{key} {value}\n'
                    for key, value in sorted(
                        Storage.hashtables[filename].items(), key=lambda item: item[1]
                    )
                )
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    def read_bin_hashes():
        CustomHashes.read_hashes(*BIN_HASHES)

    @staticmethod
    def read_wad_hashes():
        CustomHashes.read_hashes(*WAD_HASHES)

    @staticmethod
    def read_all_hashes():
        CustomHashes.read_hashes(*ALL_HASHES)

    @staticmethod
    def free_hashes(*filenames):
        for filename in filenames:
            Storage.hashtables[filename] = {}
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    def free_bin_hashes(*filenames):
        CustomHashes.free_hashes(*BIN_HASHES)

    @staticmethod
    def free_wad_hashes(*filenames):
        CustomHashes.free_hashes(*WAD_HASHES)

    @staticmethod
    def free_all_hashes():
        CustomHashes.free_hashes(*ALL_HASHES)

    @staticmethod
    def combine_custom_hashes(*filenames):
        # Compatibility shim: stores stay separate; lookups are layered in memory.
        print('hash_helper: Combine skipped: hash stores remain separate.')

    @staticmethod
    def reset_custom_hashes(*filenames):
        # Reset only the user-authored layer. CDTB and extracted data are untouched.
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        for filename in filenames:
            path = CustomHashes.local_file(filename)
            if os.path.exists(path):
                os.remove(path)
            Storage._loaded_signatures.pop(filename, None)
            Storage.hashtables[filename] = {}
        print('hash_helper: Finish: Clear Custom Hashes.')


def init():
    # load setting first
    def resolve_path(value):
        return value if os.path.isabs(value) else os.path.abspath(os.path.join(ROOT_DIR, value))
    CDTBHashes.local_dir = resolve_path(setting.get('CDTBHashes.local_dir', CDTBHashes.local_dir))
    CDTBHashes.etag_path = lepath.join(CDTBHashes.local_dir, 'etag.json')
    ExtractedHashes.local_dir = resolve_path(setting.get('ExtractedHashes.local_dir', ExtractedHashes.local_dir))
    CustomHashes.local_dir = resolve_path(setting.get('CustomHashes.local_dir', CustomHashes.local_dir))
    # ensure folder
    os.makedirs(CDTBHashes.local_dir, exist_ok=True)
    os.makedirs(ExtractedHashes.local_dir, exist_ok=True)
    os.makedirs(CustomHashes.local_dir, exist_ok=True)
