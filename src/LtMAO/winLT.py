from LtMAO import setting
import os, winreg, ctypes, uuid

# Resolve all bundled paths relative to the application, not the process
# working directory. This keeps Explorer commands valid for portable installs.
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pythonw_file = os.path.join(ROOT_DIR, 'cpy', 'pythonw.exe')
python_file = os.path.join(ROOT_DIR, 'cpy', 'python.exe')
gui_file = os.path.join(ROOT_DIR, 'src', 'gui.py')
cli_file = os.path.join(ROOT_DIR, 'src', 'cli.py')


class Context:
    pending_status_file = None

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
            'infinityQT': True,
            'LFI': True,
        },
        'sco': {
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
        'mapgeo': {
            'LFI': True,
        },
        'tex': {
            'tex2dds': True,
            'infinityQT': True,
            'LFI': True,
        },
        'dds': {
            'dds2tex': True,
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
            'infinityQT': True,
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
        'dds2png': {
            'desc': 'ImageMagick: Convert To PNG',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="dds2png" -src="%V"'
        },
        'png2dds': {
            'desc': 'ImageMagick: Convert To DDS (No Mipmap)',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="png2dds" -src="%V"'
        },
        'png2ddsmm': {
            'desc': 'ImageMagick: Convert To DDS',
            'value': f'"{os.path.abspath(python_file)}" "{os.path.abspath(cli_file)}" -t="png2ddsmm" -src="%V"'
        },
        'dds2x4x': {
            'desc': 'ImageMagick: Make 2x_, 4x_ DDS',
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
        'infinityQT': {
            'desc': 'infinityQT: Preview this file',
            'value': f'"{os.path.abspath(pythonw_file)}" "{os.path.abspath(cli_file)}" -t="infinityQT" -src="%V"'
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
    def create_submenu(shell, sub_commands, icon_file):
        # This is the original Explorer CommandStore cascade. It is machine-wide
        # and therefore deliberately runs only inside the UAC-elevated helper.
        with winreg.CreateKeyEx(
            winreg.HKEY_CLASSES_ROOT, shell, 0, winreg.KEY_WRITE
        ) as key:
            with winreg.CreateKeyEx(
                key, 'LtMAO', 0, winreg.KEY_WRITE
            ) as shell_key:
                winreg.SetValueEx(shell_key, 'MUIVerb', 0, winreg.REG_SZ, 'LtMAO')
                winreg.SetValueEx(
                    shell_key, 'Icon', 0, winreg.REG_SZ, os.path.abspath(icon_file)
                )
                winreg.SetValueEx(shell_key, 'Position', 0, winreg.REG_SZ, 'mid')
                winreg.SetValueEx(
                    shell_key, 'SubCommands', 0, winreg.REG_SZ, sub_commands
                )

    @staticmethod
    def create_command(root, cmd_name, cmd_desc, cmd_value, icon_file):
        with winreg.CreateKeyEx(
            root, cmd_name, 0, winreg.KEY_WRITE
        ) as subkey:
            winreg.SetValue(subkey, None, winreg.REG_SZ, cmd_name)
            winreg.SetValueEx(
                subkey, 'MUIVerb', 0, winreg.REG_SZ, cmd_desc
            )
            winreg.SetValueEx(
                subkey, 'Icon', 0, winreg.REG_SZ, os.path.abspath(icon_file)
            )
            with winreg.CreateKeyEx(
                subkey, 'command', 0, winreg.KEY_WRITE
            ) as command:
                winreg.SetValue(command, None, winreg.REG_SZ, cmd_value)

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
    def _notify_shell():
        try:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
        except Exception:
            pass

    @staticmethod
    def _launch_elevated(action):
        import subprocess

        status_dir = os.path.join(ROOT_DIR, 'pref')
        os.makedirs(status_dir, exist_ok=True)
        status_file = os.path.join(
            status_dir, f'winlt_context_{uuid.uuid4().hex}.status'
        )
        Context.pending_status_file = None
        params = subprocess.list2cmdline([
            gui_file, f'--winlt-{action}', status_file
        ])
        result = ctypes.windll.shell32.ShellExecuteW(
            None, 'runas', pythonw_file, params, ROOT_DIR, 1
        )
        if result <= 32:
            message = (
                'The UAC request was cancelled.'
                if result == 1223
                else f'Could not start the elevated Explorer-context operation (error {result}).'
            )
            ctypes.windll.user32.MessageBoxW(None, message, 'LtMAO', 0x30)
            return False

        Context.pending_status_file = status_file
        return True

    @staticmethod
    def request_create_contexts(icon_file):
        try:
            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            elevated = False
        if elevated:
            Context.create_contexts(icon_file)
            return True
        return Context._launch_elevated('set')

    @staticmethod
    def request_remove_contexts():
        try:
            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            elevated = False
        if elevated:
            Context.remove_contexts()
            return True
        return Context._launch_elevated('remove')

    @staticmethod
    def _log(message):
        try:
            print(message)
        except (AttributeError, OSError):
            # pythonw starts without stdout/stderr; the GUI parent receives
            # elevated-helper results through its status file instead.
            pass

    @staticmethod
    def create_contexts(icon_file):
        # Remove per-user overrides created by the previous non-elevated build,
        # otherwise they can hide this machine-wide CommandStore registration.
        for shell_id in Context.submenus:
            shell = Context.get_shell(shell_id)
            for user_menu_key in ('LtMAO', 'LtMAO.User'):
                Context._delete_key_tree(
                    winreg.HKEY_CURRENT_USER,
                    f'Software\\Classes\\{shell}\\{user_menu_key}'
                )
            commands = [
                f'LtMAO.{command_id}'
                for command_id, enabled in Context.submenus[shell_id].items()
                if enabled
            ]
            if commands:
                Context.create_submenu(
                    shell=shell,
                    sub_commands=';'.join(commands),
                    icon_file=icon_file
                )
            else:
                Context.remove_submenu(shell)

        command_store = (
            'Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\'
            'CommandStore\\shell'
        )
        with winreg.CreateKeyEx(
            winreg.HKEY_LOCAL_MACHINE, command_store, 0, winreg.KEY_WRITE
        ) as key:
            for command_id, command_info in Context.commands.items():
                Context.create_command(
                    root=key,
                    cmd_name=f'LtMAO.{command_id}',
                    cmd_desc=command_info['desc'],
                    cmd_value=command_info['value'],
                    icon_file=icon_file
                )

        Context._notify_shell()
        Context._log('winLT: Finish: Set Explorer Contexts (administrator)')

    @staticmethod
    def remove_submenu(shell):
        Context._delete_key_tree(
            winreg.HKEY_CLASSES_ROOT, f'{shell}\\LtMAO'
        )
        for user_menu_key in ('LtMAO', 'LtMAO.User'):
            Context._delete_key_tree(
                winreg.HKEY_CURRENT_USER,
                f'Software\\Classes\\{shell}\\{user_menu_key}'
            )

    @staticmethod
    def remove_contexts():
        for shell_id in Context.submenus:
            Context.remove_submenu(Context.get_shell(shell_id))

        command_store = (
            'Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\'
            'CommandStore\\shell'
        )
        for command_id in Context.commands:
            Context._delete_key_tree(
                winreg.HKEY_LOCAL_MACHINE,
                f'{command_store}\\LtMAO.{command_id}'
            )

        Context._notify_shell()
        Context._log('winLT: Finish: Remove Explorer Contexts (administrator)')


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
            shortcut.Description = 'Run LtMAO'
            shortcut.save()
        finally:
            pythoncom.CoUninitialize()

    @staticmethod
    def create_desktop(icon_file):
        import userpaths
        desktop_file = f'{userpaths.get_desktop()}/LtMAO.lnk'.replace('\\', '/')
        Shortcut.create_shortcut(desktop_file, icon_file)
        print(f'winLT: Finish: Create Desktop Shortcut: {desktop_file}')

    @staticmethod
    def create_launch(icon_file):
        launch_file = os.path.join(ROOT_DIR, 'LtMAO.lnk')
        if not os.path.exists(launch_file):
            Shortcut.create_shortcut(launch_file, icon_file)
            print(f'winLT: Finish: Create Launch Shortcut: {launch_file}')

    @staticmethod
    def update_shortcuts(icon_file):
        import userpaths
        desktop_file = f'{userpaths.get_desktop()}/LtMAO.lnk'.replace('\\', '/')
        if os.path.exists(desktop_file):
            Shortcut.create_shortcut(desktop_file, icon_file)
        launch_file = os.path.join(ROOT_DIR, 'LtMAO.lnk')
        if os.path.exists(launch_file):
            Shortcut.create_shortcut(launch_file, icon_file)