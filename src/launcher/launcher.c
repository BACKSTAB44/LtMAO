#include <windows.h>
#include <wchar.h>
#include <stdio.h>

#define PATH_CAP 32768

static BOOL join_path(wchar_t *out, size_t cap, const wchar_t *root, const wchar_t *relative) {
    int n = _snwprintf_s(out, cap, _TRUNCATE, L"%ls\\%ls", root, relative);
    return n >= 0;
}

static void show_error(const wchar_t *message, const wchar_t *path) {
    wchar_t text[PATH_CAP];
    _snwprintf_s(text, PATH_CAP, _TRUNCATE, L"%ls\n\nExpected location:\n%ls", message, path ? path : L"(unknown)");
    MessageBoxW(NULL, text, L"LtMAO launcher error", MB_OK | MB_ICONERROR);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command_line, int show) {
    (void)instance; (void)previous; (void)command_line; (void)show;
    wchar_t exe_path[PATH_CAP];
    DWORD length = GetModuleFileNameW(NULL, exe_path, PATH_CAP);
    if (length == 0 || length >= PATH_CAP) { show_error(L"Could not determine the LtMAO folder.", NULL); return 1; }
    wchar_t *slash = wcsrchr(exe_path, L'\\');
    if (!slash) { show_error(L"Could not determine the LtMAO folder.", exe_path); return 1; }
    *slash = L'\0';
    wchar_t python_path[PATH_CAP], gui_path[PATH_CAP], command[PATH_CAP * 2];
    if (!join_path(python_path, PATH_CAP, exe_path, L"cpy\\pythonw.exe") || !join_path(gui_path, PATH_CAP, exe_path, L"src\\gui.py")) { show_error(L"The LtMAO installation path is too long.", exe_path); return 1; }
    if (_snwprintf_s(command, PATH_CAP * 2, _TRUNCATE, L"\"%ls\" \"%ls\"", python_path, gui_path) < 0) { show_error(L"Could not construct the LtMAO startup command.", exe_path); return 1; }
    STARTUPINFOW startup = {0}; PROCESS_INFORMATION process = {0}; startup.cb = sizeof(startup);
    if (!CreateProcessW(python_path, command, NULL, NULL, FALSE, 0, NULL, exe_path, &startup, &process)) {
        wchar_t message[256];
        _snwprintf_s(message, 256, _TRUNCATE, L"Could not start the bundled Python runtime (Windows error %lu).", GetLastError());
        show_error(message, python_path); return 1;
    }
    CloseHandle(process.hThread); CloseHandle(process.hProcess); return 0;
}
