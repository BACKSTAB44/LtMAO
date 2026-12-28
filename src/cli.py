import sys
from argparse import ArgumentParser

def parse_arguments():
    # arg parse
    parser = ArgumentParser(
        prog='LtMAO-nxt command line interface',
        description='LtMAO-nxt tools and commands.')
    parser.add_argument('-t', '--tool', type=str,
                        help='Which tool to use: wadpack, wadunpack')
    parser.add_argument('-src', '--source', type=str, help='Input file')
    parser.add_argument('-dst', '--destination',
                        type=str, help='Output file')
    parser.add_argument(
        '--source-list-file',
        type=str,
        help='UTF-8 text file containing one input path per line'
    )
    if len(sys.argv) == 1:
        parser.print_help()
        input()
        sys.exit(-1)
    return parser.parse_args()


def ensure_curdir():
    import os, os.path
    os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0]))))


class CLI:
    @staticmethod
    def wadpack(src, dst):
        from LtMAO import wad_tool
        if dst == None:
            dst = src
            if dst.endswith('.wad'):
                dst += '.client'
            else:
                if not dst.endswith('.wad.client'):
                    dst += '.wad.client'
        wad_tool.pack(src, dst)

    @staticmethod
    def wadunpack(src, dst):
        from LtMAO import lepath, wad_tool
        if dst == None:
            dst = lepath.ext(src, '.wad.client', '.wad')
        wad_tool.unpack(src, dst, wad_tool.read_hashtables([src]))

    @staticmethod
    def wadunpack_all(src, dst):
        from LtMAO import lepath, wad_tool
        import os
        wads = [
            lepath.join(root, file)
            for root, dirs, files in os.walk(src)
            for file in files
            if file.endswith('.wad.client')
        ]
        hashtables = wad_tool.read_hashtables(wads)
        for wad in wads:
            wad_tool.unpack(wad, lepath.ext(wad, '.wad.client', '.wad'), hashtables)

    @staticmethod
    def ritobin(src, dst):
        from LtMAO import lepath, hash_helper, pyRitoFile, tools

        src_lower = src.lower()

        if src_lower.endswith('.cdtb.py'):
            dst = lepath.ext(src, '.cdtb.py', '')
        elif src_lower.endswith('.cdtb.rito'):
            dst = lepath.ext(src, '.cdtb.rito', '')
        elif src_lower.endswith('.cdtb.ritobin'):
            dst = lepath.ext(src, '.cdtb.ritobin', '')
        elif src_lower.endswith('.py'):
            dst = lepath.ext(src, '.py', '.bin')
        elif src_lower.endswith(('.ritobin', '.rito')):
            ext = '.ritobin' if src_lower.endswith('.ritobin') else '.rito'
            dst = lepath.ext(src, ext, '.bin')
        elif src_lower.endswith('.bin'):
            dst = lepath.ext(src, '.bin', '.py')
        else:
            with pyRitoFile.stream.BytesStream.reader(src) as bs:
                if pyRitoFile.wad.WADExtensioner.guess_extension(bs.read(20)) == 'bin':
                    dst = src + '.cdtb.py'

        if dst is None:
            raise ValueError(f'Could not determine output filename for: {src}')

        tools.RITOBIN.run((src, dst), dir_hashes=hash_helper.CustomHashes.local_dir)

    @staticmethod
    def ritobin_many(sources):
        """Batch selected BIN/text files through one RitoShark operation."""
        from LtMAO import lepath, hash_helper, pyRitoFile, tools
        import traceback

        file_pairs = []
        failures = 0
        for src in sources:
            try:
                src_lower = src.lower()
                dst = None

                if src_lower.endswith('.cdtb.py'):
                    dst = lepath.ext(src, '.cdtb.py', '')
                elif src_lower.endswith('.cdtb.rito'):
                    dst = lepath.ext(src, '.cdtb.rito', '')
                elif src_lower.endswith('.cdtb.ritobin'):
                    dst = lepath.ext(src, '.cdtb.ritobin', '')
                elif src_lower.endswith('.py'):
                    dst = lepath.ext(src, '.py', '.bin')
                elif src_lower.endswith('.ritobin'):
                    dst = lepath.ext(src, '.ritobin', '.bin')
                elif src_lower.endswith('.rito'):
                    dst = lepath.ext(src, '.rito', '.bin')
                elif src_lower.endswith('.bin'):
                    dst = lepath.ext(src, '.bin', '.py')
                else:
                    with pyRitoFile.stream.BytesStream.reader(src) as bs:
                        if (
                            pyRitoFile.wad.WADExtensioner.guess_extension(
                                bs.read(20)
                            ) == 'bin'
                        ):
                            dst = src + '.cdtb.py'

                if dst is None:
                    raise ValueError(
                        f'Could not determine output filename for: {src}'
                    )
                file_pairs.extend((src, dst))
            except Exception as error:
                failures += 1
                print(f'ritobin: Error: {src}: {error}')
                traceback.print_exc()

        if file_pairs:
            try:
                tools.RITOBIN.run(
                    file_pairs,
                    dir_hashes=hash_helper.CustomHashes.local_dir,
                )
            except Exception as error:
                failures += 1
                print(f'ritobin: Batch error: {error}')
                traceback.print_exc()

        return failures

    @staticmethod
    def ritobindir(src, dst, bin2py=True):
        from LtMAO import lepath, hash_helper, pyRitoFile, tools
        import os
        if bin2py:
            file_pairs = []
            for root, dirs, files in os.walk(src):
                for file in files:
                    if file.endswith('.bin'):
                        bin_file = lepath.join(root, file)
                        py_file = lepath.ext(bin_file, '.bin', '.py')
                        file_pairs.extend((bin_file, py_file))
                    else:
                        bin_file = lepath.join(root, file)
                        with pyRitoFile.stream.BytesStream.reader(bin_file) as bs:
                            if pyRitoFile.wad.WADExtensioner.guess_extension(bs.read(20)) == 'bin':
                                py_file = bin_file + '.cdtb.py'
                                file_pairs.extend((bin_file, py_file))
            tools.RITOBIN.run(file_pairs, dir_hashes=hash_helper.CustomHashes.local_dir)
        else:
            file_pairs = []
            for root, dirs, files in os.walk(src):
                for file in files:
                    # py to bin OR ritobin to bin OR rito to bin
                    if file.endswith('.py') or file.endswith('.ritobin') or file.endswith('.rito'):
                        if file.endswith('.cdtb.py'):
                            py_file = lepath.join(root, file)
                            bin_file = lepath.ext(py_file, '.cdtb.py', '')
                            file_pairs.extend((py_file, bin_file))
                        elif file.endswith('.cdtb.rito'):
                            rito_file = lepath.join(root, file)
                            bin_file = lepath.ext(rito_file, '.cdtb.rito', '')
                            file_pairs.extend((rito_file, bin_file))
                        elif file.endswith('.cdtb.ritobin'):
                            rito_file = lepath.join(root, file)
                            bin_file = lepath.ext(rito_file, '.cdtb.ritobin', '')
                            file_pairs.extend((rito_file, bin_file))
                        elif file.endswith('.ritobin'):
                            ritobin_file = lepath.join(root, file)
                            bin_file = lepath.ext(ritobin_file, '.ritobin', '.bin')
                            file_pairs.extend((ritobin_file, bin_file))
                        elif file.endswith('.rito'):
                            rito_file = lepath.join(root, file)
                            bin_file = lepath.ext(rito_file, '.rito', '.bin')
                            file_pairs.extend((rito_file, bin_file))
                        else:
                            py_file = lepath.join(root, file)
                            bin_file = lepath.ext(py_file, '.py', '.bin')
                            file_pairs.extend((py_file, bin_file))
            tools.RITOBIN.run(file_pairs)
            
    @staticmethod
    def py2ritobin(src, dst):
        from LtMAO import lepath
        import os

        if os.path.isfile(src):
            if src.lower().endswith('.py'):
                os.rename(src, lepath.ext(src, '.py', '.rito'))
            return

        if os.path.isdir(src):
            for root, dirs, files in os.walk(src):
                for file in files:
                    if file.lower().endswith('.py'):
                        old_path = os.path.join(root, file)
                        new_path = lepath.ext(old_path, '.py', '.rito')
                        os.rename(old_path, new_path)

    @staticmethod
    def ritobin2py(src, dst):
        from LtMAO import lepath
        import os

        if os.path.isfile(src):
            if src.lower().endswith(('.rito', '.ritobin')):
                os.rename(src, lepath.ext(src, os.path.splitext(src)[1], '.py'))
            return

        if os.path.isdir(src):
            for root, dirs, files in os.walk(src):
                for file in files:
                    if file.lower().endswith(('.rito', '.ritobin')):
                        old_path = os.path.join(root, file)
                        ext = os.path.splitext(file)[1]
                        new_path = lepath.ext(old_path, ext, '.py')
                        os.rename(old_path, new_path)

    @staticmethod
    def lfi(src):
        from LtMAO import hash_helper, file_inspector

        # Resolve only mappings actually referenced by the inspected file.
        file_type = file_inspector.get_file_type(src)
        hash_loader = None
        if file_type == 'bin':
            hash_loader = hash_helper.Storage.read_hashes_for_bin
        elif file_type == 'wad':
            hash_loader = hash_helper.Storage.read_hashes_for_wad

        file_inspector.inspect(
            src, file_type=file_type, hash_loader=hash_loader
        )

    @staticmethod
    def sco2scb(src, dst=None):
        from LtMAO import sco2scb
        print(f'sco2scb: {sco2scb.convert_path(src)}')

    @staticmethod
    def troygrade(src, dst=None, output_kind='troy'):
        import os
        from LtMAO import troygrade

        if not src or not os.path.exists(src):
            raise FileNotFoundError(src or 'No Troybin source selected')

        source_is_dir = os.path.isdir(src)
        source_root = (
            os.path.abspath(src)
            if source_is_dir else os.path.dirname(os.path.abspath(src))
        )
        if source_is_dir:
            files = []
            for root, dirs, names in os.walk(source_root):
                dirs.sort()
                for name in sorted(names):
                    if name.lower().endswith('.troybin'):
                        files.append(os.path.join(root, name))
        elif str(src).lower().endswith('.troybin'):
            files = [os.path.abspath(src)]
        else:
            raise ValueError('Troygrade expects a .troybin file or a directory')

        if not files:
            print('troygrade: No .troybin files found.')
            return

        output_root = os.path.abspath(dst) if dst else source_root
        successes = 0
        failures = 0
        print(f'troygrade: Start: {len(files)} file(s), {output_kind.upper()}.')
        for path in files:
            try:
                if source_is_dir:
                    relative = os.path.relpath(os.path.dirname(path), source_root)
                    out_dir = (
                        os.path.join(output_root, relative)
                        if relative != '.' else output_root
                    )
                    output_path = troygrade.output_path_for(
                        path, out_dir, output_kind
                    )
                elif dst and not os.path.isdir(dst):
                    # An explicit file destination is honored as supplied.
                    output_path = os.path.abspath(dst)
                else:
                    out_dir = output_root
                    output_path = troygrade.output_path_for(
                        path, out_dir, output_kind
                    )

                troygrade.convert_file(
                    path,
                    output_path,
                    output_kind=output_kind,
                )
                print(f'troygrade: {os.path.basename(path)} -> {output_path}')
                successes += 1
            except Exception as error:
                failures += 1
                print(f'troygrade: Error: {path}: {error}')

        print(f'troygrade: Finish: {successes} converted, {failures} failed.')

    @staticmethod
    def modpkgpack(src, dst=None):
        from LtMAO import modpkg
        print(f'modpkg: {modpkg.pack_folder(src)}')

    @staticmethod
    def modpkgunpack(src, dst=None):
        from LtMAO import modpkg
        print(f'modpkg: {modpkg.unpack_modpkg(src)}')

    @staticmethod
    def mipmapstrip(src, dst=None):
        from LtMAO import mipmap_stripper
        report = mipmap_stripper.strip_path(src)
        print(f'Ritoddstex: Strip all MipMaps: {mipmap_stripper.format_summary(report)}')

    @staticmethod
    def uvee(src):
        from LtMAO import uvee
        uvee.uvee_file(src)

    @staticmethod
    def hashextract(src):
        from LtMAO import lepath, hash_helper
        import os
        import os.path
        if os.path.isdir(src):
            file_paths = []
            for root, dirs, files in os.walk(src):
                for file in files:
                    file_paths.append(lepath.join(root, file))
            hash_helper.ExtractedHashes.extract(*file_paths)
        else:
            hash_helper.ExtractedHashes.extract(src)

    @staticmethod
    def pyntex(src, delete_junk_files=False):
        from LtMAO import pyntex
        pyntex.parse(src, delete_junk_files)

    @staticmethod
    def tex2dds(src):
        from LtMAO import Ritoddstex
        print(f'Ritoddstex: Start: To DDS: {src}')
        Ritoddstex.tex2dds(src)
        
    @staticmethod
    def dds2tex(src):
        from LtMAO import Ritoddstex
        print(f'Ritoddstex: Start: To TEX: {src}')
        Ritoddstex.dds2tex(src)
        
    @staticmethod
    def tex2ddsdir(src):
        import os
        from LtMAO import lepath, Ritoddstex
        for root, dirs, files in os.walk(src):
            for file in files:  
                if file.endswith('.tex'):
                    tex_file = lepath.join(root, file)
                    print(f'Ritoddstex: Start: To DDS: {tex_file}')
                    Ritoddstex.tex2dds(tex_file)

    @staticmethod
    def dds2texdir(src):
        import os
        from LtMAO import lepath, Ritoddstex
        for root, dirs, files in os.walk(src):
            for file in files:  
                if file.endswith('.dds'):
                    dds_file = lepath.join(root, file)
                    print(f'Ritoddstex: Start: To TEX: {dds_file}')
                    Ritoddstex.dds2tex(dds_file)

    @staticmethod
    def png2dds(src, dst):
        from LtMAO import lepath, tools
        if dst == None:
            dst = lepath.ext(src, '.png', '.dds')
        tools.Texconv.to_dds(
            src=src,
            dds=dst,
            format='dxt5',
            mipmap=False
        )

    @staticmethod
    def png2ddsmm(src, dst):
        from LtMAO import lepath, tools
        if dst == None:
            dst = lepath.ext(src, '.png', '.dds')
        tools.Texconv.to_dds(
            src=src,
            dds=dst,
            format='dxt5',
            mipmap=True
        )


    @staticmethod
    def dds2png(src, dst):
        from LtMAO import lepath, tools
        if dst == None:
            dst = lepath.ext(src, '.dds', '.png')
        tools.Texconv.to_png(
            src=src,
            png=dst,
        )

    @staticmethod
    def dds2x4x(src):
        import os
        import os.path
        from PIL import Image
        from LtMAO import lepath, tools
        with Image.open(src) as img:
            basename = os.path.basename(src)
            dirname = os.path.dirname(src)
            width_2x = img.width // 2
            height_2x = img.height // 2
            file_2x = lepath.join(dirname, '2x_'+basename)
            width_4x = img.width // 4
            height_4x = img.height // 4
            file_4x = lepath.join(dirname, '4x_'+basename)
        print(f'dds2x4x: Start: Create: {file_2x}')
        tools.Texconv.resize_dds(
            src=src,
            dst=file_2x, width=width_2x, height=height_2x
        )
        print(f'dds2x4x: Start: Create: {file_4x}')
        tools.Texconv.resize_dds(
            src=src,
            dst=file_4x, width=width_4x, height=height_4x
        )

    def wem2wav(src):
        from LtMAO import wiwawe
        wiwawe.wem2wav([src])

    def wav2wem(src):
        from LtMAO import wiwawe
        wiwawe.wav2wem([src])
    
    def ogg2wem(src):
        from LtMAO import wiwawe
        wiwawe.ogg2wem([src])

    def wem2wavdir(src):
        import os
        from LtMAO import lepath
        wem_files = []
        for root, dirs, files in os.walk(src):
            for file in files:  
                if file.endswith('.wem'):
                    wem_files.append(lepath.join(root, file)) 
        from LtMAO import wiwawe
        wiwawe.wem2wav(wem_files)

    def wav2wemdir(src):
        import os
        from LtMAO import lepath
        wav_files = []
        for root, dirs, files in os.walk(src):
            for file in files:  
                if file.endswith('.wav'):
                    wav_files.append(lepath.join(root, file)) 
        from LtMAO import wiwawe
        wiwawe.wav2wem(wav_files)
    
    def ogg2wemdir(src):
        import os
        from LtMAO import lepath
        ogg_files = []
        for root, dirs, files in os.walk(src):
            for file in files:  
                if file.endswith('.ogg'):
                    ogg_files.append(lepath.join(root, file)) 
        from LtMAO import wiwawe
        wiwawe.ogg2wem(ogg_files)

    def bnk2dir(src, dst):
        import os, os.path
        from LtMAO import bnk_tool, lepath
        if dst == None:
            dst = lepath.ext(src, '.bnk', '')
        events_file = src.replace('_audio', '_events')
        bin_file = None
        if os.path.exists(events_file):
            dirname = os.path.dirname(events_file)
            bin_files = [lepath.join(dirname, f) for f in os.listdir(dirname) if f.endswith('.bin')]
            if len(bin_files) > 0:
                print(f'Found {len(bin_files)} bin files:')
                for id, bin_file in enumerate(bin_files):
                    print(id, bin_file)
                bin_file_id = input('To select bin, enter its index: ')
                try:
                    bin_file = bin_files[int(bin_file_id)]
                except:
                    pass
        if bin_file == None:
            bin_file = ''
            events_file = ''
        bnk_tool.bnk2dir(src, dst, events_file, bin_file)
    
    def wpk2dir(src, dst):
        import os, os.path
        from LtMAO import bnk_tool, lepath
        if dst == None:
            dst = lepath.ext(src, '.wpk', '')
        events_file = lepath.ext(src, '.wpk', '.bnk').replace('_audio', '_events')
        bin_file = None
        if os.path.exists(events_file):
            dirname = os.path.dirname(events_file)
            bin_files = [lepath.join(dirname, f) for f in os.listdir(dirname) if f.endswith('.bin')]
            if len(bin_files) > 0:
                print(f'Found {len(bin_files)} bin files:')
                for id, bin_file in enumerate(bin_files):
                    print(id, bin_file)
                bin_file_id = input('To select bin, enter its index: ')
                try:
                    bin_file = bin_files[int(bin_file_id)]
                except:
                    pass
        if bin_file == None:
            bin_file = ''
            events_file = ''
        bnk_tool.bnk2dir(src, dst, events_file, bin_file)

    def dir2bnk(src, dst):
        from LtMAO import bnk_tool
        if dst == None:
            dst = src + '.bnk'
        bnk_tool.dir2bnk(src, dst, True)
    
    def dir2wpk(src, dst):
        from LtMAO import bnk_tool
        if dst == None:
            dst = src + '.wpk'
        bnk_tool.dir2bnk(src, dst, False)

    def zipfantome(src):
        import os.path, json, zipfile
        from LtMAO import lepath
        info_file = src + '/META/info.json'
        if not os.path.exists(info_file):
            raise Exception(f'zipfantome: Error:  No META/info.json found inside {src}.')

        info = {}
        with open(info_file, 'r', encoding='utf-8') as f:
            info = json.load(f)

        dst = os.path.dirname(src) + f'/{info["Name"]} V{info["Version"]} by {info["Author"]}.fantome'
        print(f'zipfantome: Start: Zip: {src} to {dst}')
        with zipfile.ZipFile(dst, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zip:
            for root, dirs, files in os.walk(src):
                for file in files:
                    filename = lepath.join(root, file)
                    arcname = lepath.rel(filename, src)
                    zip.write(filename, arcname)

    def unzipfantome(src):
        import zipfile
        from LtMAO import lepath

        dst = lepath.ext(src, '.fantome', '')
        print(f'unzipfantome: Start: Unzip: {src} to {dst}')
        with zipfile.ZipFile(src, 'r') as zip:
            zip.extractall(dst)

    def geb(src, wait=True):
        from LtMAO import bnk_tool
        bnk_tool.guess_events_bnk(src)
        if wait:
            input('Press enter to exit')

    def sync():
        from LtMAO import hash_helper
        hash_helper.init()
        hash_helper.CDTBHashes.sync_all()



def run_batch(tool, sources, destination, funcs):
    """Run one Explorer selection in a single CLI process."""
    import traceback

    if tool not in funcs:
        raise ValueError(f'Unknown context-menu tool: {tool}')
    if not sources:
        raise ValueError('The Explorer selection did not contain any files.')

    failures = 0

    if tool == 'wadunpack':
        # Match folder mode: read mappings for the selected WADs once, then
        # unpack each archive in sequence instead of starting one CLI per WAD.
        from LtMAO import lepath, wad_tool

        hashtables = wad_tool.read_hashtables(sources)
        for source in sources:
            try:
                destination = lepath.ext(source, '.wad.client', '.wad')
                wad_tool.unpack(source, destination, hashtables)
            except Exception as error:
                failures += 1
                print(f'wad_tool: Error: Unpack WAD: {source}: {error}')
                traceback.print_exc()

    elif tool == 'ritobin':
        # RitoShark receives all selected file pairs in a single batch.
        failures += CLI.ritobin_many(sources)

    elif tool == 'hashextract':
        # Use the exact same multi-input extraction path as the folder command.
        # The extractor skips damaged WADs but continues with all loose assets.
        from LtMAO import hash_helper
        failures += hash_helper.ExtractedHashes.extract(*sources) or 0

    elif tool in ('wem2wav', 'wav2wem', 'ogg2wem'):
        # List conversion stays batched; converters report failures after
        # attempting every independently processable source.
        from LtMAO import wiwawe
        try:
            getattr(wiwawe, tool)(sources)
        except Exception as error:
            failure_count = getattr(error, 'failure_count', len(sources))
            failures += min(len(sources), max(1, int(failure_count)))
            print(f'wiwawe: Error: {tool}: {error}')
            traceback.print_exc()

    elif tool == 'mipmapstrip':
        from LtMAO import mipmap_stripper
        summary = mipmap_stripper.strip_paths(sources)
        print(
            'Ritoddstex: Strip all MipMaps: '
            + mipmap_stripper.format_summary(summary)
        )
        failures += len(summary.get('errors', ()))

    else:
        for source in sources:
            try:
                if tool == 'geb':
                    CLI.geb(source, wait=False)
                else:
                    funcs[tool](source, destination)
            except Exception as error:
                failures += 1
                print(f'LtMAO context batch: Error: {tool}: {source}: {error}')
                traceback.print_exc()

    if tool == 'geb':
        input('Press enter to exit')
    elif failures:
        print(
            f'LtMAO context batch: Finished with {failures} error(s) '
            f'out of {len(sources)} file(s).'
        )
        input('Press Enter to close LtMAO...')

    return failures


def main():
    funcs = {
        'wadpack':          lambda src, dst: CLI.wadpack(src, dst),
        'wadunpack':        lambda src, dst: CLI.wadunpack(src, dst),
        'wadunpack_all':    lambda src, dst: CLI.wadunpack_all(src, dst),

        'ritobin':          lambda src, dst: CLI.ritobin(src, dst),
        'ritobindir2py':    lambda src, dst: CLI.ritobindir(src, dst, True),
        'ritobindir2bin':   lambda src, dst: CLI.ritobindir(src, dst, False),
        'py2ritobin':       lambda src, dst: CLI.py2ritobin(src, dst),
        'ritobin2py':       lambda src, dst: CLI.ritobin2py(src, dst),

        'lfi':              lambda src, dst: CLI.lfi(src),

        'troygrade_troy':       lambda src, dst: CLI.troygrade(src, dst, 'troy'),
        'troygrade_bin':        lambda src, dst: CLI.troygrade(src, dst, 'bin'),
        'troygrade_dir_troy':       lambda src, dst: CLI.troygrade(src, dst, 'troy'),
        'troygrade_dir_bin':        lambda src, dst: CLI.troygrade(src, dst, 'bin'),
        'sco2scb':          lambda src, dst: CLI.sco2scb(src, dst),

        'uvee':             lambda src, dst: CLI.uvee(src),

        'hashextract':      lambda src, dst: CLI.hashextract(src),

        'pyntex':           lambda src, dst: CLI.pyntex(src),
        'pyntexdeljunk':    lambda src, dst: CLI.pyntex(src, True),

        'tex2dds':          lambda src, dst: CLI.tex2dds(src),
        'dds2tex':          lambda src, dst: CLI.dds2tex(src),
        'tex2ddsdir':       lambda src, dst: CLI.tex2ddsdir(src),
        'dds2texdir':       lambda src, dst: CLI.dds2texdir(src),

        'dds2png':          lambda src, dst: CLI.dds2png(src, dst),
        'png2dds':          lambda src, dst: CLI.png2dds(src, dst),
        'png2ddsmm':        lambda src, dst: CLI.png2ddsmm(src, dst),

        'dds2x4x':          lambda src, dst: CLI.dds2x4x(src),

        'wem2wav':          lambda src, dst: CLI.wem2wav(src),
        'wav2wem':          lambda src, dst: CLI.wav2wem(src),
        'ogg2wem':          lambda src, dst: CLI.ogg2wem(src),
        'wem2wavdir':       lambda src, dst: CLI.wem2wavdir(src),
        'wav2wemdir':       lambda src, dst: CLI.wav2wemdir(src),
        'ogg2wemdir':       lambda src, dst: CLI.ogg2wemdir(src),

        'dir2bnk':          lambda src, dst: CLI.dir2bnk(src, dst),
        'dir2wpk':          lambda src, dst: CLI.dir2wpk(src, dst),
        'bnk2dir':          lambda src, dst: CLI.bnk2dir(src, dst),
        'wpk2dir':          lambda src, dst: CLI.wpk2dir(src, dst),

        'geb':              lambda src, dst: CLI.geb(src),

        'zipfantome':       lambda src, dst: CLI.zipfantome(src),
        'unzipfantome':     lambda src, dst: CLI.unzipfantome(src),

        'modpkgpack':       lambda src, dst: CLI.modpkgpack(src, dst),
        'modpkgunpack':     lambda src, dst: CLI.modpkgunpack(src, dst),
        'mipmapstrip':      lambda src, dst: CLI.mipmapstrip(src, dst),

        'sync':             lambda src, dst: CLI.sync(),
    }

    args = parse_arguments()
    ensure_curdir()
    if args.source_list_file:
        with open(
            args.source_list_file, 'r', encoding='utf-8-sig'
        ) as manifest:
            sources = [
                line.rstrip('\r\n')
                for line in manifest
                if line.rstrip('\r\n')
            ]

        # Guard against duplicate shell activations while keeping Explorer order.
        import os
        unique_sources = []
        seen_sources = set()
        for source in sources:
            key = os.path.normcase(os.path.abspath(source))
            if key not in seen_sources:
                seen_sources.add(key)
                unique_sources.append(source)

        return 1 if run_batch(
            args.tool, unique_sources, args.destination, funcs
        ) else 0
    else:
        funcs[args.tool](args.source, args.destination)
        return 0

if __name__ == '__main__':
    try:
        sys.exit(main() or 0)
    except Exception as e:
        import traceback
        print(traceback.format_exc())
        print(e)
        input()
        sys.exit(-1)
