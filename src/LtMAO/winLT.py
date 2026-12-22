import os
import winreg
import ctypes

# Resolve all bundled paths relative to the application, not the process
# working directory. This keeps Explorer commands valid for portable installs.
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pythonw_file = os.path.join(ROOT_DIR, 'cpy', 'pythonw.exe')
python_file = os.path.join(ROOT_DIR, 'cpy', 'python.exe')
gui_file = os.path.join(ROOT_DIR, 'src', 'gui.py')
cli_file = os.path.join(ROOT_DIR, 'src', 'cli.py')


class Context:
    submenus = {
        'Directory': {
            'RawToWad': True,
            'AllWadToRaw': True,
            'hashextract': True,
            'PT': True,
            'PTdeljunk': True,
            'ZipFantome': True,
            'RitobinDirToPy': True,
            'RitobinDirToBin': True,
            'PyToRitobinDir': True,
            'RitobinToPyDir': True,
            'tex2ddsdir': True,
            'dds2texdir': True,
            'mipmapstrip': True,
            'sco2scbdir': True,
            'troygrade_dir_troy': True,
            'troygrade_dir_bin': True,
            'troygrade_dir_bin_legacy': True,

            'modpkgpack': True,
            'dir2bnk': True,
            'dir2wpk': True,
            'wem2wavdir': True,
            'wav2wemdir': True,
            'ogg2wemdir': True
        }, 
        'No Extension': {
            'RitobinToPy': True,
        },
        'wad': {
            'WadToRaw': True,
            'hashextract': True,
            'PT': True,
            'PTdeljunk': True,
            'LFI': True,
        },
        'bin': {
            'RitobinToPy': True,
            'hashextract': True,
            'LFI': True,
        },
        'py': {
            'RitobinToBin': True,
            'PyToRitobin': True,
        },
        'rito': {
            'RitobinToBin': True,
            'Ritobin2Py': True,
        },
        'ritobin': {
            'RitobinToBin': True,
            'Ritobin2Py': True,
        },
        'skl': {
            'hashextract': True,
            'LFI': True,
        },
        'skn': {
            'UVEE': True,
            'hashextract': True,
            'LFI': True,
        },
        'troybin': {
            'troygrade_troy': True,
            'troygrade_bin': True,
            'troygrade_bin_legacy': True,
        },
        'sco': {
            'sco2scb': True,
            'UVEE': True,
            'LFI': True,
        },
        'scb': {
            'UVEE': True,
            'LFI': True,
        },
        'anm': {
            'LFI': True,
        },
        'blnd': {
            'LFI': True,
        },
        'mapgeo': {
            'LFI': True,
        },
        'tex': {
            'tex2dds': True,
            'mipmapstrip': True,
            'LFI': True,
        },
        'dds': {
            'dds2tex': True,
            'mipmapstrip': True,
            'dds2png': True,
            'dds2x4x': True,
        },
        'png': {
            'png2ddsmm': True,
            'png2dds': True,
        },
        'bnk': {
            'bnk2dir': True,
            'geb': True,
            'LFI': True,
        },
        'wpk': {
            'wpk2dir': True,
            'geb': True,
            'LFI': True,
        },
        'wem': {
            'wem2wav': True,
        },
        'wav': {
            'wav2wem': True,
        },
        'ogg': {
            'ogg2wem': True,
        },
        'fantome': {
            'UnzipFantome': True,
        },
        'modpkg': {
            'modpkgunpack': True,
        },
    }

    commands = {
        'RawToWad': {
            'desc': 'wad_tool: Pack To WAD',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wadpack" -src="%V"'
        },
        'WadToRaw': {
            'desc': 'wad_tool: Unpack To Folder',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wadunpack" -src="%V"'
        },
        'AllWadToRaw': {
            'desc': 'wad_tool: Unpack All WAD',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wadunpack_all" -src="%V"'
        },
        'RitobinToPy': {
            'desc': 'ritobin: Convert To PY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobin" -src="%V"'
        },
        'RitobinToBin': {
            'desc': 'ritobin: Convert To BIN',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobin" -src="%V"'
        },
        'RitobinDirToPy': {
            'desc': 'ritobin: Convert All BIN To PY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobindir2py" -src="%V"'
        },
        'RitobinDirToBin': {
            'desc': 'ritobin: Convert All PY To BIN',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobindir2bin" -src="%V"'
        },
        'PyToRitobinDir': {
            'desc': 'ritobin: Rename All PY To RITO',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="py2ritobin" -src="%V"'
        },
        'PyToRitobin': {
            'desc': 'ritobin: Rename To RITO',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="py2ritobin" -src="%V"'
        },
        'RitobinToPyDir': {
            'desc': 'ritobin: Rename All RITO To PY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobin2py" -src="%V"'
        },
        'Ritobin2Py': {
            'desc': 'ritobin: Rename To PY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ritobin2py" -src="%V"'
        },
        'sco2scb': {
            'desc': 'sco2scb: Convert .SCO to .SCB',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="sco2scb" -src="%V"'
        },
        'sco2scbdir': {
            'desc': 'sco2scb: Convert All .SCO to .SCB',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="sco2scb" -src="%V"'
        },
        'troygrade_troy': {
            'desc': 'Troygrade: Convert to .TROY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_troy" -src="%V"'
        },
        'troygrade_bin': {
            'desc': 'Troygrade: Convert to .BIN',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_bin" -src="%V"'
        },
        'troygrade_bin_legacy': {
            'desc': 'Troygrade: Convert to .BIN (Legacy)',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_bin_legacy" -src="%V"'
        },
        'troygrade_dir_troy': {
            'desc': 'Troygrade: Convert All .TROYBIN to .TROY',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_dir_troy" -src="%V"'
        },
        'troygrade_dir_bin': {
            'desc': 'Troygrade: Convert All .TROYBIN to .BIN',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_dir_bin" -src="%V"'
        },
        'troygrade_dir_bin_legacy': {
            'desc': 'Troygrade: Convert All .TROYBIN to .BIN (Legacy)',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="troygrade_dir_bin_legacy" -src="%V"'
        },
        'modpkgpack': {
            'desc': 'modpkg: Pack Modpkg',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="modpkgpack" -src="%V"'
        },
        'modpkgunpack': {
            'desc': 'modpkg: Unpack Modpkg',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="modpkgunpack" -src="%V"'
        },
        'LFI': {
            'desc': 'file_inspector: Print infos as JSON',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="lfi" -src="%V"'
        },
        'UVEE': {
            'desc': 'uvee: Extract UVs out as PNGs',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="uvee" -src="%V"'
        },
        'hashextract': {
            'desc': 'hash_helper: Extract hashes',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="hashextract" -src="%V"'
        },
        'PT': {
            'desc': 'pyntex: Check mentioned, missing, junk files of BINs',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="pyntex" -src="%V"'
        },
        'PTdeljunk': {
            'desc': 'pyntex: Remove junk files',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="pyntexdeljunk" -src="%V"'
        },
        'tex2dds': {
            'desc': 'Ritoddstex: Convert To DDS',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="tex2dds" -src="%V"'
        },
        'dds2tex': {
            'desc': 'Ritoddstex: Convert To TEX',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dds2tex" -src="%V"'
        },
        'tex2ddsdir': {
            'desc': 'Ritoddstex: Convert All TEX To DDS',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="tex2ddsdir" -src="%V"'
        },
        'dds2texdir': {
            'desc': 'Ritoddstex: Convert All DDS To TEX',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dds2texdir" -src="%V"'
        },
        'mipmapstrip': {
            'desc': 'Ritoddstex: Strip all Mipmaps',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="mipmapstrip" -src="%V"'
        },
        'dds2png': {
            'desc': 'Texconv: Convert To PNG',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dds2png" -src="%V"'
        },
        'png2dds': {
            'desc': 'Texconv: Convert To DDS (No Mipmap)',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="png2dds" -src="%V"'
        },
        'png2ddsmm': {
            'desc': 'Texconv: Convert To DDS',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="png2ddsmm" -src="%V"'
        },
        'dds2x4x': {
            'desc': 'Texconv: Make 2x_, 4x_ DDS',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dds2x4x" -src="%V"'
        },
        'wem2wav': {
            'desc': 'wiwawe: Convert To WAV',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wem2wav" -src="%V"'
        },
        'wav2wem': {
            'desc': 'wiwawe: Convert To WEM',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wav2wem" -src="%V"'
        },
        'ogg2wem': {
            'desc': 'wiwawe: Convert To WEM',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ogg2wem" -src="%V"'
        },
        'wem2wavdir': {
            'desc': 'wiwawe: Convert All WEM To WAV',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wem2wavdir" -src="%V"'
        },
        'wav2wemdir': {
            'desc': 'wiwawe: Convert All WAV To WEM',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wav2wemdir" -src="%V"'
        },
        'ogg2wemdir': {
            'desc': 'wiwawe: Convert All OGG To WEM',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="ogg2wemdir" -src="%V"'
        },
        'ZipFantome': {
            'desc': 'Fantome: Zip archive',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="zipfantome" -src="%V"'
        },
        'UnzipFantome': {
            'desc': 'Fantome: Unzip archive',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="unzipfantome" -src="%V"'
        },
        'dir2bnk': {
            'desc': 'bnk_tool: Pack To BNK',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dir2bnk" -src="%V"'
        },
        'dir2wpk': {
            'desc': 'bnk_tool: Pack To WPK',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dir2wpk" -src="%V"'
        },
        'bnk2dir': {
            'desc': 'bnk_tool: Unpack To Folder',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="bnk2dir" -src="%V"'
        },
        'wpk2dir': {
            'desc': 'bnk_tool: Unpack To Folder',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="wpk2dir" -src="%V"'
        },
        'geb': {
            'desc': 'bnk_tool: Guess name of Voice Events BNK',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="geb" -src="%V"'
        },
    }

    @staticmethod
    def get_shell(shell_id):
        if shell_id == 'Directory':
            return 'Directory\\shell'
        elif shell_id == 'No Extension':
            return 'SystemFileAssociations\\.\\shell'
        elif shell_id == 'wad':
            return 'SystemFileAssociations\\.client\\shell'
        else:
            return f'SystemFileAssociations\\.{shell_id}\\shell'

    @staticmethod
    def _delete_key_tree(root, subkey):
        try:
            with winreg.OpenKey(
                root, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE
            ) as key:
                while winreg.QueryInfoKey(key)[0]:
                    child = winreg.EnumKey(key, 0)
                    Context._delete_key_tree(key, child)
            winreg.DeleteKey(root, subkey)
        except FileNotFoundError:
            pass

    @staticmethod
    def _machine_menu_exists(shell):
        # Older LtMAO versions registered this key machine-wide. Detect it so
        # a per-user LegacyDisable marker can keep that old menu hidden.
        path = f'Software\\Classes\\{shell}\\LtMAO'
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ
            ):
                return True
        except FileNotFoundError:
            return False

    @staticmethod
    def _hide_legacy_machine_menu(shell, exists):
        if not exists:
            return

        path = f'Software\\Classes\\{shell}\\LtMAO'
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE
        ) as key:
            # This per-user marker hides the previous machine-wide verb
            # without needing permission to delete its HKLM registration.
            winreg.SetValueEx(key, 'LegacyDisable', 0, winreg.REG_SZ, '')

    @staticmethod
    def _notify_shell():
        try:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
        except Exception:
            pass

    @staticmethod
    def _log(message):
        try:
            print(message)
        except (AttributeError, OSError):
            # pythonw starts without stdout/stderr.
            pass

    @staticmethod
    def create_contexts(icon_file):
        # Register directly under HKCU\\Software\\Classes. This is merged into
        # HKCR for the current user and does not require administrator access.
        hkcu = winreg.HKEY_CURRENT_USER
        icon_file = os.path.abspath(icon_file)

        for shell_id, configured_commands in Context.submenus.items():
            shell = Context.get_shell(shell_id)
            menu_path = f'Software\\Classes\\{shell}\\LtMAO'
            legacy_machine_menu = Context._machine_menu_exists(shell)

            # Rebuild this user's menu from scratch so removed commands and
            # old CommandStore references cannot linger.
            Context._delete_key_tree(hkcu, menu_path)
            Context._delete_key_tree(
                hkcu, f'Software\\Classes\\{shell}\\LtMAO.User'
            )

            enabled_commands = [
                command_id
                for command_id, enabled in configured_commands.items()
                if enabled and command_id in Context.commands
            ]

            if not enabled_commands:
                Context._hide_legacy_machine_menu(shell, legacy_machine_menu)
                continue

            with winreg.CreateKeyEx(
                hkcu, menu_path, 0, winreg.KEY_WRITE
            ) as menu_key:
                winreg.SetValueEx(
                    menu_key, 'MUIVerb', 0, winreg.REG_SZ, 'LtMAO'
                )
                winreg.SetValueEx(
                    menu_key, 'Icon', 0, winreg.REG_SZ, icon_file
                )
                winreg.SetValueEx(
                    menu_key, 'Position', 0, winreg.REG_SZ, 'mid'
                )
                # Empty SubCommands tells Explorer to use the child shell
                # verbs below this key, as Quartz does.
                winreg.SetValueEx(
                    menu_key, 'SubCommands', 0, winreg.REG_SZ, ''
                )

            for index, command_id in enumerate(enabled_commands):
                command_info = Context.commands[command_id]
                verb_key_path = (
                    f'{menu_path}\\shell\\{index:03d}_{command_id}'
                )
                with winreg.CreateKeyEx(
                    hkcu, verb_key_path, 0, winreg.KEY_WRITE
                ) as verb_key:
                    winreg.SetValueEx(
                        verb_key, 'MUIVerb', 0, winreg.REG_SZ,
                        command_info['desc']
                    )
                    winreg.SetValueEx(
                        verb_key, 'Icon', 0, winreg.REG_SZ, icon_file
                    )

                command_value = command_info['value']
                if shell_id != 'Directory':
                    # File associations receive the selected file (%1);
                    # Directory verbs receive the selected folder (%V).
                    command_value = command_value.replace('"%V"', '"%1"')

                with winreg.CreateKeyEx(
                    hkcu, f'{verb_key_path}\\command', 0, winreg.KEY_WRITE
                ) as command_key:
                    winreg.SetValue(
                        command_key, None, winreg.REG_SZ, command_value
                    )

        Context._notify_shell()
        Context._log('winLT: Finish: Set Explorer Contexts (current user)')

    @staticmethod
    def remove_contexts():
        hkcu = winreg.HKEY_CURRENT_USER
        for shell_id in Context.submenus:
            shell = Context.get_shell(shell_id)
            legacy_machine_menu = Context._machine_menu_exists(shell)
            Context._delete_key_tree(
                hkcu, f'Software\\Classes\\{shell}\\LtMAO'
            )
            Context._delete_key_tree(
                hkcu, f'Software\\Classes\\{shell}\\LtMAO.User'
            )
            Context._hide_legacy_machine_menu(shell, legacy_machine_menu)

        Context._notify_shell()
        Context._log('winLT: Finish: Remove Explorer Contexts (current user)')


class Shortcut:
    @staticmethod
    def create_shortcut(path, icon_file):
        # Shortcut creation runs in a background worker during startup.
        # COM must be initialized separately on every thread that uses it.
        import pywin32_bootstrap
        import pythoncom

        pythoncom.CoInitialize()
        try:
            from win32com.client import Dispatch

            shell = Dispatch('WScript.Shell')
            shortcut = shell.CreateShortCut(path)
            shortcut.Targetpath = os.path.abspath(pythonw_file)
            shortcut.WorkingDirectory = ROOT_DIR
            shortcut.Arguments = f'"{gui_file}"'
            shortcut.IconLocation = os.path.abspath(icon_file)
            shortcut.Description = 'Run LtMAO-nxt'
            shortcut.save()
        finally:
            pythoncom.CoUninitialize()

    @staticmethod
    def _migrate_legacy_shortcut(legacy_file, new_file):
        # Rename shortcuts from the previous LtMAO branding instead of leaving
        # duplicate old/new entries after the application updates itself.
        if not os.path.exists(legacy_file):
            return
        if os.path.exists(new_file):
            os.remove(legacy_file)
        else:
            os.replace(legacy_file, new_file)

    @staticmethod
    def create_desktop(icon_file):
        import userpaths
        desktop_dir = userpaths.get_desktop()
        desktop_file = f'{desktop_dir}/LtMAO.lnk'.replace('\\', '/')
        legacy_file = f'{desktop_dir}/LtMAO-nxt.lnk'.replace('\\', '/')
        Shortcut._migrate_legacy_shortcut(legacy_file, desktop_file)
        Shortcut.create_shortcut(desktop_file, icon_file)
        print(f'winLT: Finish: Create Desktop Shortcut: {desktop_file}')

    @staticmethod
    def create_launch(icon_file):
        launch_file = os.path.join(ROOT_DIR, 'LtMAO.lnk')
        legacy_file = os.path.join(ROOT_DIR, 'LtMAO-nxt.lnk')
        Shortcut._migrate_legacy_shortcut(legacy_file, launch_file)
        if not os.path.exists(launch_file):
            Shortcut.create_shortcut(launch_file, icon_file)
            print(f'winLT: Finish: Create Launch Shortcut: {launch_file}')

    @staticmethod
    def update_shortcuts(icon_file):
        import userpaths
        desktop_dir = userpaths.get_desktop()
        desktop_file = f'{desktop_dir}/LtMAO.lnk'.replace('\\', '/')
        legacy_file = f'{desktop_dir}/LtMAO-nxt.lnk'.replace('\\', '/')
        Shortcut._migrate_legacy_shortcut(legacy_file, desktop_file)
        if os.path.exists(desktop_file):
            Shortcut.create_shortcut(desktop_file, icon_file)
        launch_file = os.path.join(ROOT_DIR, 'LtMAO.lnk')
        legacy_file = os.path.join(ROOT_DIR, 'LtMAO-nxt.lnk')
        Shortcut._migrate_legacy_shortcut(legacy_file, launch_file)
        if os.path.exists(launch_file):
            Shortcut.create_shortcut(launch_file, icon_file)