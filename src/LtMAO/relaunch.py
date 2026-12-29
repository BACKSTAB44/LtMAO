"""Start LtMAO again once this LtMAO has exited.

The launcher allows one GUI at a time, so a new one started by a still running
LtMAO only says that LtMAO is already open. Instead a small hidden process is
started which waits for this one to end and then starts the new one.
"""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

SYNCHRONIZE = 0x00100000
ASFW_ANY = -1
WAIT_LIMIT_MS = 60_000


def after_exit(root, command):
    """Run `command` in `root` after the current process ends."""
    python = os.path.join(root, 'cpy', 'pythonw.exe')
    if not os.path.isfile(python):
        python = sys.executable
    subprocess.Popen(
        [python, '-I', os.path.abspath(__file__), str(os.getpid()), *command],
        cwd=root,
        close_fds=True,
    )
    if os.name == 'nt':
        # Lets the new window open in front instead of only in the taskbar.
        ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)


def _wait_for_exit(pid):
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    process = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not process:     # it has already ended
        return
    kernel32.WaitForSingleObject(process, WAIT_LIMIT_MS)
    kernel32.CloseHandle(process)


if __name__ == '__main__':
    _wait_for_exit(int(sys.argv[1]))
    try:
        subprocess.Popen(sys.argv[2:], close_fds=True)
    except OSError as error:
        ctypes.windll.user32.MessageBoxW(
            None, f'Could not restart LtMAO:\n\n{error}', 'LtMAO', 0x10)
