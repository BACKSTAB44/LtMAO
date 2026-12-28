import os
import shutil
import tempfile
from xml.sax.saxutils import quoteattr

from . import lepath, tools


# Retained for compatibility with callers that inspect the old cache paths.
wiwawe_dir = './pref/wiwawe'
wsources_file = f'{wiwawe_dir}/wiwawe.wsources'
input_dir = f'{wiwawe_dir}/input'
ouput_dir = f'{wiwawe_dir}/output'


def copy_wav_to_input(wav_files, target_input_dir=None, errors=None):
    """Copy WAVs to Wwise's flat source directory without basename collisions.

    Wwise's ExternalSourcesList identifies sources by the filename inside one
    root directory. Two files from different folders can share a basename, so
    assign a unique staging name to every distinct source path.
    """
    target_input_dir = target_input_dir or input_dir
    os.makedirs(target_input_dir, exist_ok=True)

    source_paths = []
    seen_sources = set()
    for wav_file in wav_files:
        normalized = os.path.normcase(os.path.abspath(os.fspath(wav_file)))
        if normalized in seen_sources:
            continue
        seen_sources.add(normalized)
        source_paths.append(os.fspath(wav_file))

    stems = [
        os.path.splitext(os.path.basename(path))[0]
        for path in source_paths
    ]
    reserved = {stem.casefold() for stem in stems}
    used = set()
    map_sounds = {}

    for index, (wav_file, stem) in enumerate(zip(source_paths, stems), 1):
        staging_stem = stem
        folded = staging_stem.casefold()
        if folded in used:
            suffix = 1
            while True:
                candidate = f'{stem}__ltmao_{suffix}'
                candidate_folded = candidate.casefold()
                if candidate_folded not in reserved and candidate_folded not in used:
                    staging_stem = candidate
                    folded = candidate_folded
                    break
                suffix += 1

        used.add(folded)
        input_file = os.path.join(target_input_dir, f'{staging_stem}.wav')
        try:
            shutil.copy2(wav_file, input_file)
        except Exception as error:
            if errors is None:
                raise
            errors.append((wav_file, str(error)))
            continue
        map_sounds[staging_stem] = [wav_file]

    return map_sounds


def generate_wsources(
    map_sounds,
    target_input_dir=None,
    target_wsources_file=None,
):
    target_input_dir = target_input_dir or input_dir
    target_wsources_file = target_wsources_file or wsources_file
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>\n',
        '<ExternalSourcesList SchemaVersion="1" Root='
        + quoteattr(lepath.abs(target_input_dir))
        + '>\n',
    ]
    for basename in map_sounds:
        lines.append(
            '\t<Source Path='
            + quoteattr(f'{basename}.wav')
            + ' Conversion="Vorbis Quality High" />\n'
        )
    lines.append('</ExternalSourcesList>')
    with open(target_wsources_file, 'w', encoding='utf-8', newline='') as output:
        output.writelines(lines)


def convert_inputs(target_wsources_file=None, target_output_dir=None):
    target_wsources_file = target_wsources_file or wsources_file
    target_output_dir = target_output_dir or ouput_dir
    process = tools.WWiseConsole.to_wem(
        lepath.abs(target_wsources_file),
        lepath.abs(target_output_dir),
    )
    if process.returncode != 0:
        raise RuntimeError(
            f'WwiseConsole conversion failed with exit code {process.returncode}.'
        )
    return process


def copy_output_to_wem(map_sounds, target_output_dir=None):
    target_output_dir = target_output_dir or ouput_dir
    map_wems = {}
    for root, _directories, files in os.walk(target_output_dir):
        for filename in files:
            stem, extension = os.path.splitext(filename)
            if extension.casefold() == '.wem':
                map_wems[stem.casefold()] = os.path.join(root, filename)

    errors = []
    for basename, source_files in map_sounds.items():
        output_file = map_wems.get(basename.casefold())
        for wav_file in source_files:
            if output_file is None:
                errors.append((wav_file, f'Wwise did not create {basename}.wem'))
                continue
            wem_file = lepath.ext(wav_file, '.wav', '.wem')
            try:
                shutil.copy2(output_file, wem_file)
            except Exception as error:
                errors.append((wav_file, str(error)))

    return errors


def reset_cache():
    # Remove the legacy cache path; active conversions use private workspaces.
    shutil.rmtree(wiwawe_dir, ignore_errors=True)


def _convert_wav_batch(wav_files):
    """Run one isolated Wwise batch and return file-specific failures."""
    pref_dir = os.path.abspath('./pref')
    os.makedirs(pref_dir, exist_ok=True)
    workspace = tempfile.mkdtemp(prefix='.wiwawe-', dir=pref_dir)
    target_input_dir = os.path.join(workspace, 'input')
    target_output_dir = os.path.join(workspace, 'output')
    target_wsources_file = os.path.join(workspace, 'wiwawe.wsources')

    errors = []
    conversion_failed = False
    try:
        map_sounds = copy_wav_to_input(
            wav_files,
            target_input_dir,
            errors=errors,
        )
        if map_sounds:
            try:
                generate_wsources(
                    map_sounds,
                    target_input_dir,
                    target_wsources_file,
                )
                convert_inputs(target_wsources_file, target_output_dir)
            except Exception as error:
                conversion_failed = True
                print(f'wiwawe: Wwise batch conversion failed: {error}')
                for source_files in map_sounds.values():
                    for source_file in source_files:
                        errors.append((source_file, str(error)))

            # Never publish output from a failed Wwise process. The caller will
            # retry those sources one at a time and only copy successful results.
            if not conversion_failed:
                errors.extend(copy_output_to_wem(map_sounds, target_output_dir))
    finally:
        shutil.rmtree(workspace, ignore_errors=True)

    return errors, conversion_failed


def wav2wem(wav_files):
    wav_files = list(wav_files)
    if not wav_files:
        return

    batch_errors, conversion_failed = _convert_wav_batch(wav_files)
    if conversion_failed:
        # A failed Wwise batch can still have produced some output files, but
        # its non-zero status makes the result untrustworthy. Re-convert each
        # source independently so one bad WAV cannot discard the good ones.
        retry_paths = list(wav_files)
    else:
        retry_paths = list(dict.fromkeys(path for path, _error in batch_errors))

    if retry_paths:
        remaining_errors = []
        for wav_file in retry_paths:
            errors, single_failed = _convert_wav_batch([wav_file])
            if single_failed and not errors:
                errors = [(wav_file, 'Wwise failed to convert this WAV')]
            remaining_errors.extend(errors)
        _raise_conversion_errors('WAV to WEM conversion', remaining_errors)




class ConversionBatchError(RuntimeError):
    """A conversion failed for a known subset of a multi-file operation."""

    def __init__(self, operation, errors):
        self.errors = tuple(errors)
        self.failure_count = len(self.errors)
        details = '\n'.join(
            f'  {path}: {message}' for path, message in self.errors
        )
        super().__init__(
            f'{operation} failed for {self.failure_count} file(s):\n{details}'
        )


def _raise_conversion_errors(operation, errors):
    if errors:
        raise ConversionBatchError(operation, errors)


def wem2wav(wem_files):
    errors = []
    for wem_file in wem_files:
        try:
            process = tools.VGMStream.to_wav(wem_file)
            if process.returncode != 0:
                raise RuntimeError(f'vgmstream exited with code {process.returncode}')
        except Exception as error:
            errors.append((wem_file, str(error)))
    _raise_conversion_errors('WEM to WAV conversion', errors)


def ogg2wem(ogg_files):
    ogg_files = list(ogg_files)
    if not ogg_files:
        return

    errors = []
    pref_dir = os.path.abspath('./pref')
    os.makedirs(pref_dir, exist_ok=True)

    # Do not create temporary WAVs next to the user's OGG files. That could
    # overwrite and later delete an existing WAV with the same basename.
    with tempfile.TemporaryDirectory(prefix='.ogg2wem-', dir=pref_dir) as workspace:
        converted = []
        for index, ogg_file in enumerate(ogg_files):
            wav_file = os.path.join(workspace, f'{index:08d}.wav')
            try:
                process = tools.VGMStream.to_wav(ogg_file, wav_file)
                if process.returncode != 0:
                    raise RuntimeError(
                        f'vgmstream exited with code {process.returncode}'
                    )
                if not os.path.isfile(wav_file):
                    raise FileNotFoundError('vgmstream did not create the WAV output')
                converted.append((ogg_file, wav_file))
            except Exception as error:
                errors.append((ogg_file, str(error)))

        if converted:
            temporary_wavs = [wav_file for _ogg_file, wav_file in converted]
            wwise_error = None
            try:
                # wav2wem already retries only the failed/missing WAVs
                # individually after a failed Wwise batch.
                wav2wem(temporary_wavs)
            except Exception as error:
                wwise_error = str(error)
                print(f'wiwawe: Wwise conversion error: {wwise_error}')

            for ogg_file, wav_file in converted:
                temporary_wem = lepath.ext(wav_file, '.wav', '.wem')
                if not os.path.isfile(temporary_wem):
                    errors.append((
                        ogg_file,
                        wwise_error or 'Wwise did not create the WEM output',
                    ))
                    continue

                destination = lepath.ext(ogg_file, '.ogg', '.wem')
                try:
                    shutil.copy2(temporary_wem, destination)
                except Exception as error:
                    errors.append((ogg_file, str(error)))

    _raise_conversion_errors('OGG to WEM conversion', errors)


def init():
    # Nothing to prepare: work folders are created by the first conversion.
    pass
