#define _WIN32_WINNT 0x0A00

#include <windows.h>
#include <shobjidl.h>
#include <wchar.h>

#define PATH_CAP 32768

typedef int (__cdecl *PyMainFunction)(int, wchar_t **);

static BOOL join_path(
    wchar_t *out,
    size_t capacity,
    const wchar_t *root,
    const wchar_t *relative
) {
    int length = _snwprintf_s(
        out, capacity, _TRUNCATE, L"%ls\\%ls", root, relative
    );
    return length >= 0;
}

static void show_error(const wchar_t *message, const wchar_t *path) {
    wchar_t text[PATH_CAP];
    _snwprintf_s(
        text,
        PATH_CAP,
        _TRUNCATE,
        L"%ls\n\nExpected location:\n%ls",
        message,
        path ? path : L"(unknown)"
    );
    MessageBoxW(
        NULL,
        text,
        L"LtMAO launcher error",
        MB_OK | MB_ICONERROR
    );
}

static void show_win32_error(
    const wchar_t *message,
    const wchar_t *path,
    DWORD error
) {
    wchar_t details[512];
    _snwprintf_s(
        details,
        512,
        _TRUNCATE,
        L"%ls (Windows error %lu).",
        message,
        error
    );
    show_error(details, path);
}

int WINAPI wWinMain(
    HINSTANCE instance,
    HINSTANCE previous,
    PWSTR command_line,
    int show
) {
    (void)instance;
    (void)previous;
    (void)command_line;
    (void)show;

    wchar_t exe_path[PATH_CAP];
    DWORD length = GetModuleFileNameW(NULL, exe_path, PATH_CAP);
    if (length == 0 || length >= PATH_CAP) {
        show_error(L"Could not determine the LtMAO folder.", NULL);
        return 1;
    }

    wchar_t *slash = wcsrchr(exe_path, L'\\');
    if (!slash) {
        show_error(L"Could not determine the LtMAO folder.", exe_path);
        return 1;
    }
    *slash = L'\0';

    wchar_t python_dir[PATH_CAP];
    wchar_t pyside_dir[PATH_CAP];
    wchar_t python_dll_path[PATH_CAP];
    wchar_t python_path[PATH_CAP];
    wchar_t gui_path[PATH_CAP];

    if (
        !join_path(python_dir, PATH_CAP, exe_path, L"cpy") ||
        !join_path(
            pyside_dir,
            PATH_CAP,
            exe_path,
            L"cpy\\Lib\\site-packages\\PySide6"
        ) ||
        !join_path(
            python_dll_path,
            PATH_CAP,
            exe_path,
            L"cpy\\python313.dll"
        ) ||
        !join_path(
            python_path,
            PATH_CAP,
            exe_path,
            L"cpy\\pythonw.exe"
        ) ||
        !join_path(
            gui_path,
            PATH_CAP,
            exe_path,
            L"src\\gui.py"
        )
    ) {
        show_error(L"The LtMAO installation path is too long.", exe_path);
        return 1;
    }

    if (!SetCurrentDirectoryW(exe_path)) {
        show_win32_error(
            L"Could not set the LtMAO working directory",
            exe_path,
            GetLastError()
        );
        return 1;
    }

    /*
     * Give Windows a stable application identity before Qt creates any
     * windows. The executable's VERSIONINFO and icon resources supply the
     * friendly Task Manager name and application icon.
     */
    SetCurrentProcessExplicitAppUserModelID(L"BACKSTAB44.LtMAO");

    /*
     * The Python runtime and its extension modules use DLLs from cpy.
     * Register that directory without changing the machine-wide PATH.
     */
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)) {
        show_win32_error(
            L"Could not configure the bundled Python DLL search path",
            python_dir,
            GetLastError()
        );
        return 1;
    }

    DLL_DIRECTORY_COOKIE python_cookie = AddDllDirectory(python_dir);
    if (!python_cookie) {
        show_win32_error(
            L"Could not register the bundled Python DLL directory",
            python_dir,
            GetLastError()
        );
        return 1;
    }

    /*
     * PySide6 adds its package directory to PATH so Qt image plugins such as
     * qsvg.dll can locate Qt6Svg.dll. SetDefaultDllDirectories deliberately
     * disables PATH-based DLL lookup, so register that directory explicitly.
     */
    DLL_DIRECTORY_COOKIE pyside_cookie = AddDllDirectory(pyside_dir);
    if (!pyside_cookie) {
        DWORD error = GetLastError();
        RemoveDllDirectory(python_cookie);
        show_win32_error(
            L"Could not register the bundled PySide6 DLL directory",
            pyside_dir,
            error
        );
        return 1;
    }

    HMODULE python_dll = LoadLibraryExW(
        python_dll_path,
        NULL,
        LOAD_LIBRARY_SEARCH_DEFAULT_DIRS |
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR
    );
    if (!python_dll) {
        DWORD error = GetLastError();
        RemoveDllDirectory(pyside_cookie);
        RemoveDllDirectory(python_cookie);
        show_win32_error(
            L"Could not load the bundled Python 3.13 runtime",
            python_dll_path,
            error
        );
        return 1;
    }

    PyMainFunction py_main = (PyMainFunction)GetProcAddress(
        python_dll,
        "Py_Main"
    );
    if (!py_main) {
        DWORD error = GetLastError();
        FreeLibrary(python_dll);
        RemoveDllDirectory(pyside_cookie);
        RemoveDllDirectory(python_cookie);
        show_win32_error(
            L"The bundled Python runtime does not export Py_Main",
            python_dll_path,
            error
        );
        return 1;
    }

    /*
     * Run the GUI inside this LtMAO.exe process. argv[0] deliberately points
     * to the bundled pythonw.exe so sys.executable and the existing portable
     * runtime detection remain unchanged. The real Windows image/process,
     * including its Task Manager identity and icon, is still LtMAO.exe.
     *
     * python313._pth beside python313.dll supplies the isolated module paths.
     */
    wchar_t *python_argv[] = {
        python_path,
        gui_path
    };
    int result = py_main(2, python_argv);

    FreeLibrary(python_dll);
    RemoveDllDirectory(pyside_cookie);
        RemoveDllDirectory(python_cookie);
    return result;
}
