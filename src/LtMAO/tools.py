import os, subprocess, tempfile
from LtMAO import lepath, ritobin_text

def block_and_stream_process_output(process, log_message_header=''):
    for line in process.stdout:
        msg = line.decode().strip().replace('\\', '/')
        if msg != '':
            print(log_message_header + msg)
    process.wait()

def block_and_stream_nothing(process):
    process.wait()


class Texconv:
    local_file = './res/tools/texconv.exe'

    @staticmethod
    def _run(src, dst, options):
        src_path = lepath.abs(src)
        dst_path = lepath.abs(dst)
        output_dir = os.path.dirname(dst_path) or os.getcwd()
        os.makedirs(output_dir, exist_ok=True)

        output_ext = os.path.splitext(dst_path)[1]
        if not output_ext:
            raise ValueError(f'Texconv output path must have a file extension: {dst_path}')

        source_stem = os.path.splitext(os.path.basename(src_path))[0]
        with tempfile.TemporaryDirectory(
            prefix='.ltmao-texconv-',
            dir=output_dir
        ) as temp_dir:
            cmds = [
                lepath.abs(Texconv.local_file),
                *options,
                '-y',
                '-o',
                temp_dir,
                src_path,
            ]
            process = subprocess.Popen(
                cmds,
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            block_and_stream_process_output(process, 'Texconv: ')
            if process.returncode != 0:
                raise RuntimeError(
                    f'Texconv failed with exit code {process.returncode}: {src_path}'
                )

            expected_name = f'{source_stem}{output_ext}'.lower()
            generated_files = [
                os.path.join(temp_dir, name)
                for name in os.listdir(temp_dir)
                if os.path.splitext(name)[1].lower() == output_ext.lower()
            ]
            output_path = next(
                (
                    path for path in generated_files
                    if os.path.basename(path).lower() == expected_name
                ),
                None,
            )
            if output_path is None:
                if len(generated_files) == 1:
                    output_path = generated_files[0]
                else:
                    raise FileNotFoundError(
                        f'Texconv did not create the expected {output_ext} output '
                        f'for {src_path}.'
                    )

            os.replace(output_path, dst_path)

        return process

    @staticmethod
    def to_png(src, png):
        return Texconv._run(src, png, ['-ft', 'png'])

    @staticmethod
    def to_dds(src, dds, format='dxt5', mipmap=False):
        format_name = {
            'dxt1': 'BC1_UNORM',
            'dxt5': 'BC3_UNORM',
        }.get(str(format).lower(), 'BC3_UNORM')
        mip_levels = '0' if mipmap else '1'
        return Texconv._run(
            src,
            dds,
            ['-ft', 'dds', '-f', format_name, '-m', mip_levels],
        )

    @staticmethod
    def resize_dds(src, dst, width, height):
        return Texconv._run(
            src,
            dst,
            ['-ft', 'dds', '-w', str(width), '-h', str(height)],
        )

class VGMStream:
    local_file = './res/tools/vgmstream/vgmstream-cli.exe'

    @staticmethod
    def to_wav(src, dst=None):
        if dst == None:
            dst = '.'.join(src.split('.')[:-1] + ['wav']) 
        cmds = [
            lepath.abs(VGMStream.local_file),
            '-o',
            dst,
            src,
        ]
        # vgmstream output is intentionally discarded. DEVNULL avoids
        # creating a pipe that can fill while several independent WEMs are
        # decoded concurrently.
        p = subprocess.Popen(
            cmds,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        p.wait()
        return p
    

class WWiseConsole:
    local_file = './res/wiwawe/WwiseApp/Authoring/x64/Release/bin/WwiseConsole.exe'
    wproj_file = './res/wiwawe/WwiseLeagueProjects/WWiseLeagueProjects.wproj'

    @staticmethod
    def to_wem(wsources_file, output_dir):
        cmds = [
            WWiseConsole.local_file,
            'convert-external-source',
            lepath.abs(WWiseConsole.wproj_file),
            '--source-file',
            lepath.abs(wsources_file),
            '--output',
            lepath.abs(output_dir)
        ]
        p = subprocess.Popen(
            cmds, creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        block_and_stream_process_output(p, 'WwiseConsole: ')
        return p
    
class RITOBIN:
    # LeagueToolkit ritobin-tools v0.2.4 handles text-to-BIN conversion.
    # v0.2.4 supports 8-byte BIN Hash values, the legacy .py text extension,
    # and null-pointer text from Moonshadow and Ritoshark converters.
    local_file = './res/tools/ritobin-tools.exe'
    native_bin_to_text_file = './res/tools/ritoshark-bin2py.exe'

    @staticmethod
    def _is_text_input(input_file, output_file):
        lower = input_file.lower()
        if lower.endswith(('.py', '.rito', '.ritobin')):
            return True
        try:
            with open(input_file, 'rb') as stream:
                magic = stream.read(4)
            if magic in (b'PROP', b'PTCH'):
                return False
        except OSError:
            pass
        # For a not-yet-created path (useful for command planning/tests), infer
        # direction from the requested output extension.
        return not output_file.lower().endswith(('.py', '.rito', '.ritobin'))

    @staticmethod
    def build_commands(file_pairs, dir_hashes=None):
        """Build ritobin-tools commands while preserving every requested output path.

        Conventional pairs are batched into one CLI call. Pairs with custom
        output names use an explicit --output argument and their own process.
        """
        if len(file_pairs) % 2:
            raise ValueError('RITOBIN.run expects input/output file pairs.')

        executable = lepath.abs(RITOBIN.local_file)
        global_args = ['--hashtable', lepath.abs(dir_hashes)] if dir_hashes else []
        batches = {}
        custom = []
        text_extensions = ('.py', '.rito', '.ritobin')

        for index in range(0, len(file_pairs), 2):
            input_file = file_pairs[index]
            output_file = file_pairs[index + 1]
            output_lower = output_file.lower()
            is_text_input = RITOBIN._is_text_input(input_file, output_file)

            if is_text_input:
                if not input_file.lower().endswith(text_extensions):
                    custom.append((input_file, output_file, 'to_bin', None))
                    continue
                source_extension = next(
                    ext for ext in text_extensions if input_file.lower().endswith(ext)
                )
                default_output = input_file[:-len(source_extension)] + '.bin'
                if (output_lower.endswith('.bin') and
                        os.path.normcase(os.path.abspath(default_output)) ==
                        os.path.normcase(os.path.abspath(output_file))):
                    batches.setdefault(('to_bin', None), []).append(input_file)
                else:
                    custom.append((input_file, output_file, 'to_bin', None))
            else:
                output_extension = next(
                    (ext[1:] for ext in text_extensions if output_lower.endswith(ext)),
                    'py',
                )
                if input_file.lower().endswith('.bin'):
                    default_output = input_file[:-4] + '.' + output_extension
                else:
                    default_output = None
                if (default_output is not None and
                        os.path.normcase(os.path.abspath(default_output)) ==
                        os.path.normcase(os.path.abspath(output_file))):
                    batches.setdefault(('to_text', output_extension), []).append(input_file)
                else:
                    custom.append((input_file, output_file, 'to_text', output_extension))

        commands = []
        for (direction, extension), inputs in batches.items():
            command = [executable, *global_args, 'convert', *inputs]
            if direction == 'to_bin':
                command.extend(('--to', 'bin'))
            else:
                command.extend(('--ext', extension))
            commands.append(command)

        for input_file, output_file, direction, extension in custom:
            command = [executable, *global_args, 'convert', input_file]
            if direction == 'to_bin':
                command.extend(('--to', 'bin'))
            else:
                command.extend(('--ext', extension))
            command.extend(('--output', output_file))
            commands.append(command)

        return commands

    @staticmethod
    def _is_hash_metadata_error(output_lines):
        """Return True only for errors that plausibly need fresh property-hasher metadata."""
        import re

        message = (output_lines if isinstance(output_lines, str) else "\n".join(output_lines)).lower()
        patterns = (
            r"type mismatch.{0,160}hash\s*\[\s*u(?:32|64)\s*\].{0,100}(?:string|text)",
            r"(?:expected|expecting)\s+hash\s*\[\s*u(?:32|64)\s*\].{0,100}(?:string|text)",
            r"hash\s*\[\s*u(?:32|64)\s*\].{0,120}(?:string|text)",
            r"(?:hash|hasher|hash algorithm).{0,120}(?:algorithm|metadata).{0,100}(?:missing|required|unknown|unsupported|mismatch)",
        )
        return any(re.search(pattern, message, re.IGNORECASE | re.DOTALL) for pattern in patterns)

    @staticmethod
    def _run_captured_command(command):
        """Run one command, spooling output to disk after a small memory limit.

        Output is held until the exit code is known because a successful
        metadata retry must suppress the first attempt's parser diagnostics.
        SpooledTemporaryFile keeps normal logs in memory but spills large logs
        to the system temporary directory instead of growing RAM without bound.
        The caller must close the returned output stream.
        """
        import tempfile

        try:
            process = subprocess.Popen(
                command,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            return None, None, exc, ''

        output_stream = tempfile.SpooledTemporaryFile(
            max_size=1024 * 1024,
            mode='w+t',
            encoding='utf-8',
            newline='',
        )
        error_tail = ''
        try:
            if process.stdout is not None:
                for raw_line in process.stdout:
                    if isinstance(raw_line, bytes):
                        line = raw_line.decode('utf-8', errors='replace').rstrip()
                    else:
                        line = str(raw_line).rstrip()
                    if line:
                        output_stream.write(line + '\n')
                        error_tail = (error_tail + line + '\n')[-65536:]
            return process.wait(), output_stream, None, error_tail
        except Exception:
            output_stream.close()
            raise



    @staticmethod
    def _discard_captured_output(output):
        """Close captured converter output without displaying its contents."""
        close = getattr(output, 'close', None)
        if callable(close):
            close()

    @staticmethod
    def _run_native_bin_to_text(file_pairs, dir_hashes, hash_helper):
        """Convert BIN files through the batched native RitoShark reader/writer.

        The helper loads BIN-name tables once, resolves only FILE hashes used by
        this batch, and keeps all parsing/printing in compiled Rust. Files the
        native reader cannot safely parse are returned for the legacy Python
        writer instead of aborting the whole folder conversion.
        """
        import json
        import tempfile

        executable = lepath.abs(RITOBIN.native_bin_to_text_file)
        if not os.path.isfile(executable):
            return set(), {}

        command = [executable]
        with tempfile.TemporaryDirectory(prefix='ltmao-bin2py-') as temp_dir:
            manifest_path = os.path.join(temp_dir, 'manifest.json')
            with open(manifest_path, 'w', encoding='utf-8', newline='') as manifest:
                json.dump(
                    [
                        [file_pairs[index], file_pairs[index + 1]]
                        for index in range(0, len(file_pairs), 2)
                    ],
                    manifest,
                    ensure_ascii=False,
                    separators=(',', ':'),
                )
            command.extend(('--manifest', manifest_path))

            custom_hash_dir = None
            if dir_hashes:
                # Resolve configured locations before passing them to the sidecar.
                hash_helper.init()
                hash_directories = (
                    ('--cdtb-dir', hash_helper.CDTBHashes.local_dir),
                    ('--extracted-dir', hash_helper.ExtractedHashes.local_dir),
                )
                for option, directory in hash_directories:
                    if directory:
                        command.extend((option, lepath.abs(directory)))
                custom_hash_dir = hash_helper.CustomHashes.local_dir

            # The bundled native EXE may predate direct files.txt support. Feed it
            # the same plain path list through a temporary standard game-hash table;
            # the mod's own files.txt remains untouched and path-only.
            files_txt_overlay = RITOBIN._prepare_native_files_txt_overlay(
                temp_dir,
                (
                    file_pairs[index]
                    for index in range(0, len(file_pairs), 2)
                ),
                custom_hash_dir,
            )
            effective_custom_dir = files_txt_overlay or custom_hash_dir
            if effective_custom_dir:
                command.extend(('--custom-dir', lepath.abs(effective_custom_dir)))

            process = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )

        completed = set()
        errors = {}
        for line in process.stdout.splitlines():
            if line.startswith('OK\t'):
                try:
                    completed.add(int(line[3:]))
                except ValueError:
                    pass
            elif line.startswith('ERR\t'):
                parts = line.split('\t', 2)
                if len(parts) >= 2:
                    try:
                        errors[int(parts[1])] = parts[2] if len(parts) > 2 else 'native conversion failed'
                    except ValueError:
                        pass

        if process.returncode != 0 and not completed:
            detail = process.stderr.strip() or process.stdout.strip()
            if detail:
                detail = detail[-1600:]
            raise RuntimeError(
                f'native BIN-to-PY helper exited with code {process.returncode}'
                + (f': {detail}' if detail else '')
            )

        return completed, errors

    @staticmethod
    def _load_files_txt_hashes(bin_paths):
        """Read Quartz-style files.txt path lists for the supplied BINs.

        Each non-empty line is a path by itself; there is no hash column. The
        path is hashed with WADHasher's lowercase XXH64 convention so the
        Python compatibility reader can resolve matching FILE values.
        """
        from LtMAO.pyRitoFile.wad import WADHasher

        roots = {}
        for bin_path in bin_paths:
            current = os.path.dirname(os.path.abspath(bin_path))
            while current:
                if (os.path.isdir(os.path.join(current, 'data')) or
                        os.path.isdir(os.path.join(current, 'assets'))):
                    roots.setdefault(os.path.normcase(current), current)
                    break
                parent = os.path.dirname(current)
                if parent == current:
                    break
                current = parent

        resolved = {}
        for root in roots.values():
            files_txt = os.path.join(root, 'files.txt')
            try:
                with open(files_txt, 'r', encoding='utf-8-sig', errors='replace') as stream:
                    for line in stream:
                        path = line.strip()
                        if not path:
                            continue
                        # Do not split or parse a leading hash: files.txt is
                        # strictly one plain relative path per line.
                        resolved.setdefault(WADHasher.raw_to_hex(path), path)
            except FileNotFoundError:
                continue
            except OSError as exc:
                print(f'ritobin: Could not read {files_txt}: {exc}')

        return resolved

    @staticmethod
    def _prepare_native_files_txt_overlay(temp_dir, bin_paths, custom_hash_dir=None):
        """Build a temporary hash-table overlay for the bundled native helper.

        `files.txt` itself is a plain path list. This adapter hashes those paths
        and writes the helper's existing `<hash> <path>` table format outside the
        mod, allowing even an older bundled EXE to resolve the paths.
        """
        files_txt_hashes = RITOBIN._load_files_txt_hashes(bin_paths)
        if not files_txt_hashes:
            return None

        import shutil

        overlay_dir = os.path.join(temp_dir, 'files-txt-hashes')
        os.makedirs(overlay_dir, exist_ok=True)

        # The native helper accepts one custom directory. Preserve the user's
        # custom tables there before adding the per-conversion files.txt overlay.
        if custom_hash_dir and os.path.isdir(custom_hash_dir):
            table_names = (
                'hashes.binentries.txt',
                'hashes.binhashes.txt',
                'hashes.bintypes.txt',
                'hashes.binfields.txt',
                'hashes.game.txt',
                'hashes.lcu.txt',
            )
            for filename in table_names:
                source = os.path.join(custom_hash_dir, filename)
                if os.path.isfile(source):
                    shutil.copy2(source, os.path.join(overlay_dir, filename))

        game_table = os.path.join(overlay_dir, 'hashes.game.txt')
        with open(game_table, 'a', encoding='utf-8', newline='\n') as stream:
            for hash_value, path in sorted(files_txt_hashes.items()):
                stream.write(f'{hash_value} {path}\n')

        return overlay_dir

    @staticmethod
    def run(file_pairs, dir_hashes=None):
        """Use native RitoShark for BIN-to-text with LtMAO Python fallback; ritobin-tools for text-to-BIN.

        Native conversions are batched so the Rust process and hash mappings are
        initialized once for an entire file/folder operation.
        """
        if not file_pairs:
            return
        if len(file_pairs) % 2:
            raise ValueError('RITOBIN.run expects input/output file pairs.')

        print(f'ritobin: Start: Process {len(file_pairs) // 2} files.')

        bin_to_text_pairs = []
        text_to_bin_pairs = []
        text_extensions = ('.py', '.rito', '.ritobin')

        for index in range(0, len(file_pairs), 2):
            input_file = file_pairs[index]
            output_file = file_pairs[index + 1]
            is_binary_input = not RITOBIN._is_text_input(input_file, output_file)
            if (is_binary_input
                    and output_file.lower().endswith(text_extensions)):
                bin_to_text_pairs.extend((input_file, output_file))
            else:
                text_to_bin_pairs.extend((input_file, output_file))

        failures = []

        # Prefer the native RitoShark converter for speed. The original Python
        # reader/writer remains the compatibility fallback for legacy or
        # otherwise unsupported BINs, and is used automatically if the sidecar
        # has not been built yet.
        if bin_to_text_pairs:
            from LtMAO import hash_helper, ritobin
            native_completed = set()
            native_errors = {}
            try:
                native_completed, native_errors = RITOBIN._run_native_bin_to_text(
                    bin_to_text_pairs, dir_hashes, hash_helper
                )
            except Exception as exc:
                print(f'ritobin: Native BIN-to-PY helper unavailable: {exc}')

            for pair_index, error in native_errors.items():
                if 0 <= pair_index < len(bin_to_text_pairs) // 2:
                    print(
                        'ritobin: Native fallback: '
                        f'{bin_to_text_pairs[pair_index * 2]}: {error}'
                    )

            fallback_pairs = []
            for pair_index in range(0, len(bin_to_text_pairs), 2):
                if pair_index // 2 not in native_completed:
                    fallback_pairs.extend((
                        bin_to_text_pairs[pair_index],
                        bin_to_text_pairs[pair_index + 1],
                    ))

            if fallback_pairs:
                hash_tables = None
                if dir_hashes:
                    # Load merged CDTB + extracted + custom mappings only when
                    # the compatibility writer actually needs to run.
                    hash_helper.CustomHashes.read_all_hashes()
                    hash_tables = hash_helper.Storage.hashtables

                files_txt_hashes = RITOBIN._load_files_txt_hashes(
                    fallback_pairs[index]
                    for index in range(0, len(fallback_pairs), 2)
                )
                if files_txt_hashes:
                    # Keep this conversion's files.txt overlay local rather than
                    # mutating LtMAO's shared, persistent hash-table cache.
                    from collections import ChainMap

                    hash_tables = dict(hash_tables or {})
                    hash_tables['hashes.game.txt'] = ChainMap(
                        hash_tables.get('hashes.game.txt', {}),
                        files_txt_hashes,
                    )

                for index in range(0, len(fallback_pairs), 2):
                    input_file = fallback_pairs[index]
                    output_file = fallback_pairs[index + 1]
                    try:
                        output_dir = os.path.dirname(os.path.abspath(output_file))
                        if output_dir:
                            os.makedirs(output_dir, exist_ok=True)
                        ritobin.bin_to_text(input_file, output_file, hash_tables)
                    except Exception as exc:
                        failures.append((input_file, output_file, exc))

        # Prepare temporary text copies for Ritobin compatibility: normalize
        # Moonshadow-style comma field separators and annotate metadata-defined
        # scalar Hash strings. The original .py files are never modified. If
        # ritobin-tools reports a likely Hash/string type mismatch, silently
        # refresh metadata outside the 12-hour cooldown and retry once.
        if text_to_bin_pairs:
            prepared_pairs = []
            temporary_inputs = []
            prepared_to_original = []
            metadata_retry_attempted = False
            try:
                for index in range(0, len(text_to_bin_pairs), 2):
                    input_file = text_to_bin_pairs[index]
                    output_file = text_to_bin_pairs[index + 1]
                    try:
                        prepared_input, temporary_path, replacements = (
                            ritobin_text.make_temporary_conversion_input(input_file)
                        )
                        if temporary_path:
                            temporary_inputs.append(temporary_path)
                        prepared_pairs.extend((prepared_input, output_file))
                        prepared_to_original.append((prepared_input, (input_file, output_file)))
                    except Exception as exc:
                        failures.append((input_file, output_file, exc))

                commands = RITOBIN.build_commands(prepared_pairs, dir_hashes)
                for command_index, command in enumerate(commands):
                    return_code, output_stream, launch_error, error_tail = RITOBIN._run_captured_command(command)

                    if launch_error is not None:
                        failures.append((command, None, launch_error))
                        continue

                    if return_code == 0:
                        RITOBIN._discard_captured_output(output_stream)
                        continue

                    # Only hash/string parser errors can invalidate a metadata
                    # assumption. Syntax errors and unrelated failures do not
                    # trigger a metadata request.
                    if (not metadata_retry_attempted
                            and RITOBIN._is_hash_metadata_error(error_tail)):
                        metadata_retry_attempted = True
                        refreshed, _refresh_source = ritobin_text.refresh_metadata_for_retry()
                        if refreshed:
                            # Re-prepare the current failed command AND every
                            # command not yet executed. Their original temporary
                            # inputs may contain annotations from stale metadata.
                            pending_original_pairs = []
                            for pending_command in commands[command_index:]:
                                for prepared_input, original_pair in prepared_to_original:
                                    if prepared_input not in pending_command:
                                        continue
                                    # Multiple custom-output conversions may use
                                    # the same source path. Match their --output
                                    # target too, so no pair is duplicated/lost.
                                    if ('--output' in pending_command
                                            and original_pair[1] not in pending_command):
                                        continue
                                    pending_original_pairs.extend(original_pair)

                            retry_pairs = []
                            for retry_index in range(0, len(pending_original_pairs), 2):
                                original_input = pending_original_pairs[retry_index]
                                original_output = pending_original_pairs[retry_index + 1]
                                try:
                                    retry_input, retry_temporary, _ = (
                                        ritobin_text.make_temporary_conversion_input(original_input)
                                    )
                                    if retry_temporary:
                                        temporary_inputs.append(retry_temporary)
                                    retry_pairs.extend((retry_input, original_output))
                                except Exception as exc:
                                    failures.append((original_input, original_output, exc))

                            try:
                                retry_commands = RITOBIN.build_commands(retry_pairs, dir_hashes)
                            except Exception as exc:
                                RITOBIN._discard_captured_output(output_stream)
                                failures.append((command, return_code, exc))
                                break

                            if not retry_commands:
                                RITOBIN._discard_captured_output(output_stream)
                                failures.append((command, return_code, error_tail))
                                break

                            # The remaining work has now been rebuilt from fresh
                            # metadata. Suppress the first error and do not resume
                            # the stale original command list.
                            RITOBIN._discard_captured_output(output_stream)
                            for retry_command in retry_commands:
                                retry_code, retry_output, retry_launch_error, _retry_tail = (
                                    RITOBIN._run_captured_command(retry_command)
                                )
                                if retry_launch_error is not None:
                                    failures.append((retry_command, None, retry_launch_error))
                                elif retry_code != 0:
                                    RITOBIN._discard_captured_output(retry_output)
                                    failures.append((retry_command, retry_code, _retry_tail))
                                else:
                                    RITOBIN._discard_captured_output(retry_output)
                            break

                    # Refresh was unavailable, the error was unrelated, or this
                    # run already used its one retry. Show the original diagnostics.
                    RITOBIN._discard_captured_output(output_stream)
                    failures.append((command, return_code, error_tail))
            finally:
                for temporary_path in temporary_inputs:
                    try:
                        os.remove(temporary_path)
                    except OSError:
                        pass

        if failures:
            first_failure = failures[0]
            detail = first_failure[2] if len(first_failure) > 2 else None
            if detail is None and len(first_failure) > 1 and isinstance(first_failure[1], int):
                detail = f'converter exited with code {first_failure[1]}'
            if detail is not None:
                detail_text = str(detail).strip()
                if detail_text:
                    # Keep the useful part of miette/rust diagnostics instead of
                    # reducing the error to its final box-drawing border.
                    detail_lines = detail_text.splitlines()
                    detail = '\n'.join(detail_lines[-12:])
                    if len(detail) > 2400:
                        detail = detail[-2400:]
                else:
                    detail = None
            suffix = f': {detail}' if detail else ''
            raise RuntimeError(
                f'Ritobin conversion failed for {len(failures)} file(s)/command(s){suffix}.'
            )
