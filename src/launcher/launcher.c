#define _WIN32_WINNT 0x0A00

#include <windows.h>
#include <shobjidl.h>
#include <wchar.h>
#include <shellapi.h>
#include <stdlib.h>
#include <limits.h>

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



static BOOL acquire_mutex(HANDLE mutex, DWORD timeout_ms) {
    DWORD result = WaitForSingleObject(mutex, timeout_ms);
    if (result == WAIT_OBJECT_0 || result == WAIT_ABANDONED) {
        return TRUE;
    }
    if (result == WAIT_TIMEOUT) {
        SetLastError(ERROR_TIMEOUT);
    }
    return FALSE;
}

static ULONGLONG file_last_write_ticks(const wchar_t *path) {
    WIN32_FILE_ATTRIBUTE_DATA attributes;
    if (!GetFileAttributesExW(
            path, GetFileExInfoStandard, &attributes
        )) {
        return 0;
    }

    ULARGE_INTEGER value;
    value.LowPart = attributes.ftLastWriteTime.dwLowDateTime;
    value.HighPart = attributes.ftLastWriteTime.dwHighDateTime;
    return value.QuadPart;
}

static int run_context_menu(
    int argc,
    wchar_t **argv,
    const wchar_t *root_dir
) {
    const wchar_t *tool = NULL;
    const wchar_t *source = NULL;

    for (int index = 1; index < argc; ++index) {
        if (wcscmp(argv[index], L"--tool") == 0 && index + 1 < argc) {
            tool = argv[++index];
        } else if (
            wcscmp(argv[index], L"--source") == 0 &&
            index + 1 < argc
        ) {
            source = argv[++index];
        }
    }

    if (!tool || !source || !tool[0] || !source[0]) {
        show_error(
            L"The Explorer context-menu request is missing its tool or file path.",
            root_dir
        );
        return 1;
    }

    for (const wchar_t *character = tool; *character; ++character) {
        if (
            !((*character >= L'a' && *character <= L'z') ||
              (*character >= L'A' && *character <= L'Z') ||
              (*character >= L'0' && *character <= L'9') ||
              *character == L'_' || *character == L'-')
        ) {
            show_error(L"The context-menu tool name is invalid.", tool);
            return 1;
        }
    }

    DWORD attributes = GetFileAttributesW(source);
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        show_win32_error(
            L"Could not access the selected file",
            source,
            GetLastError()
        );
        return 1;
    }

    HWND foreground = GetForegroundWindow();
    HWND owner_window = foreground
        ? GetAncestor(foreground, GA_ROOTOWNER)
        : NULL;
    if (!owner_window) {
        owner_window = foreground;
    }

    wchar_t mutex_name[512];
    wchar_t queue_path[PATH_CAP];
    wchar_t temp_directory[PATH_CAP];

    if (
        _snwprintf_s(
            mutex_name,
            sizeof(mutex_name) / sizeof(mutex_name[0]),
            _TRUNCATE,
            L"Local\\LtMAO.ContextBatch.%ls.%p",
            tool,
            owner_window
        ) < 0
    ) {
        show_error(L"Could not create the context-menu batch name.", root_dir);
        return 1;
    }

    DWORD temp_length = GetTempPathW(PATH_CAP, temp_directory);
    if (temp_length == 0 || temp_length >= PATH_CAP) {
        show_win32_error(
            L"Could not locate the Windows temporary folder",
            NULL,
            GetLastError()
        );
        return 1;
    }

    if (
        _snwprintf_s(
            queue_path,
            PATH_CAP,
            _TRUNCATE,
            L"%lsLtMAO_ContextBatch_%ls_%p.txt",
            temp_directory,
            tool,
            owner_window
        ) < 0
    ) {
        show_error(L"The context-menu batch path is too long.", temp_directory);
        return 1;
    }

    HANDLE mutex = CreateMutexW(NULL, FALSE, mutex_name);
    if (!mutex) {
        show_win32_error(
            L"Could not create the context-menu batch lock",
            mutex_name,
            GetLastError()
        );
        return 1;
    }

    if (!acquire_mutex(mutex, 5000)) {
        DWORD error = GetLastError();
        CloseHandle(mutex);
        show_win32_error(
            L"Could not acquire the context-menu batch lock",
            mutex_name,
            error
        );
        return 1;
    }

    HANDLE queue = CreateFileW(
        queue_path,
        GENERIC_READ | FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_TEMPORARY,
        NULL
    );
    if (queue == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not create the context-menu file queue",
            queue_path,
            error
        );
        return 1;
    }

    BOOL leader = FALSE;
    LARGE_INTEGER queue_size;
    if (!GetFileSizeEx(queue, &queue_size)) {
        DWORD error = GetLastError();
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not inspect the context-menu file queue",
            queue_path,
            error
        );
        return 1;
    }

    if (queue_size.QuadPart == 0) {
        leader = TRUE;
    } else {
        FILETIME last_write;
        FILETIME current_time;
        if (GetFileTime(queue, NULL, NULL, &last_write)) {
            ULARGE_INTEGER last_value;
            ULARGE_INTEGER current_value;
            last_value.LowPart = last_write.dwLowDateTime;
            last_value.HighPart = last_write.dwHighDateTime;
            GetSystemTimeAsFileTime(&current_time);
            current_value.LowPart = current_time.dwLowDateTime;
            current_value.HighPart = current_time.dwHighDateTime;

            /* Recover a queue left behind by a helper that was terminated. */
            const ULONGLONG stale_after = 10ULL * 10000000ULL;
            if (
                current_value.QuadPart > last_value.QuadPart &&
                current_value.QuadPart - last_value.QuadPart > stale_after
            ) {
                CloseHandle(queue);
                queue = CreateFileW(
                    queue_path,
                    GENERIC_READ | FILE_APPEND_DATA,
                    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                    NULL,
                    CREATE_ALWAYS,
                    FILE_ATTRIBUTE_TEMPORARY,
                    NULL
                );
                if (queue == INVALID_HANDLE_VALUE) {
                    DWORD error = GetLastError();
                    ReleaseMutex(mutex);
                    CloseHandle(mutex);
                    show_win32_error(
                        L"Could not reset an old context-menu file queue",
                        queue_path,
                        error
                    );
                    return 1;
                }
                leader = TRUE;
            }
            /*
             * A non-empty, recent queue already has a leader. Leave this
             * helper as an appender; only an empty or stale queue may elect
             * the current process as leader.
             *
             * If GetFileTime fails, remain a non-leader. Competing consumers
             * could otherwise both try to move the same queue into a manifest.
             */
        }
    }

    size_t source_length = wcslen(source);
    if (source_length > INT_MAX) {
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_error(L"The selected file path is too long.", source);
        return 1;
    }

    int utf8_length = WideCharToMultiByte(
        CP_UTF8,
        WC_ERR_INVALID_CHARS,
        source,
        (int)source_length,
        NULL,
        0,
        NULL,
        NULL
    );
    if (utf8_length <= 0) {
        DWORD error = GetLastError();
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not encode the selected file path",
            source,
            error
        );
        return 1;
    }

    char *line = (char *)malloc((size_t)utf8_length + 1);
    if (!line) {
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_error(L"Not enough memory to queue the selected file.", source);
        return 1;
    }

    int converted = WideCharToMultiByte(
        CP_UTF8,
        WC_ERR_INVALID_CHARS,
        source,
        (int)source_length,
        line,
        utf8_length,
        NULL,
        NULL
    );
    if (converted != utf8_length) {
        DWORD error = GetLastError();
        free(line);
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not encode the selected file path",
            source,
            error
        );
        return 1;
    }
    line[utf8_length] = '\n';

    DWORD bytes_written = 0;
    BOOL write_ok = WriteFile(
        queue,
        line,
        (DWORD)utf8_length + 1,
        &bytes_written,
        NULL
    );
    free(line);
    if (!write_ok || bytes_written != (DWORD)utf8_length + 1) {
        DWORD error = GetLastError();
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not queue the selected file",
            source,
            error
        );
        return 1;
    }

    if (!FlushFileBuffers(queue)) {
        DWORD error = GetLastError();
        CloseHandle(queue);
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not flush the context-menu file queue",
            queue_path,
            error
        );
        return 1;
    }
    CloseHandle(queue);
    ReleaseMutex(mutex);

    /* Every other per-file Explorer activation only appends its path and exits. */
    if (!leader) {
        CloseHandle(mutex);
        return 0;
    }

    /*
     * Explorer can invoke a static file verb once for each selected item.
     * Wait until its burst of helper launches has stopped, then consume the
     * complete list once. These helpers are native and do not initialize Python.
     */
    ULONGLONG started = GetTickCount64();
    ULONGLONG last_change = started;
    ULONGLONG last_write_ticks = file_last_write_ticks(queue_path);
    while (GetTickCount64() - started < 10000) {
        Sleep(50);
        ULONGLONG now = GetTickCount64();
        ULONGLONG current_ticks = file_last_write_ticks(queue_path);
        if (current_ticks && current_ticks != last_write_ticks) {
            last_write_ticks = current_ticks;
            last_change = now;
        }
        if (now - last_change >= 500) {
            break;
        }
    }

    if (!acquire_mutex(mutex, 5000)) {
        DWORD error = GetLastError();
        CloseHandle(mutex);
        show_win32_error(
            L"Could not finalize the context-menu file selection",
            queue_path,
            error
        );
        return 1;
    }

    wchar_t manifest_path[PATH_CAP];
    if (!GetTempFileNameW(temp_directory, L"ltm", 0, manifest_path)) {
        DWORD error = GetLastError();
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not create the context-menu batch manifest",
            temp_directory,
            error
        );
        return 1;
    }

    /* GetTempFileName creates an empty file; replace it with the queued paths. */
    DeleteFileW(manifest_path);
    if (!MoveFileExW(queue_path, manifest_path, MOVEFILE_REPLACE_EXISTING)) {
        DWORD error = GetLastError();
        ReleaseMutex(mutex);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not finalize the context-menu batch manifest",
            queue_path,
            error
        );
        return 1;
    }
    ReleaseMutex(mutex);

    wchar_t python_path[PATH_CAP];
    wchar_t cli_path[PATH_CAP];
    wchar_t child_command[PATH_CAP * 3];
    if (
        !join_path(python_path, PATH_CAP, root_dir, L"cpy\\python.exe") ||
        !join_path(cli_path, PATH_CAP, root_dir, L"src\\cli.py")
    ) {
        DeleteFileW(manifest_path);
        CloseHandle(mutex);
        show_error(L"The LtMAO context-menu command path is too long.", root_dir);
        return 1;
    }

    if (
        _snwprintf_s(
            child_command,
            sizeof(child_command) / sizeof(child_command[0]),
            _TRUNCATE,
            L"\"%ls\" \"%ls\" --tool \"%ls\" --source-list-file \"%ls\"",
            python_path,
            cli_path,
            tool,
            manifest_path
        ) < 0
    ) {
        DeleteFileW(manifest_path);
        CloseHandle(mutex);
        show_error(L"The LtMAO context-menu command line is too long.", root_dir);
        return 1;
    }

    STARTUPINFOW startup = {0};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process = {0};

    if (!CreateProcessW(
            python_path,
            child_command,
            NULL,
            NULL,
            FALSE,
            CREATE_NEW_CONSOLE,
            NULL,
            root_dir,
            &startup,
            &process
        )) {
        DWORD error = GetLastError();
        DeleteFileW(manifest_path);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not start the LtMAO batch operation",
            python_path,
            error
        );
        return 1;
    }

    DWORD wait_result = WaitForSingleObject(process.hProcess, INFINITE);
    if (wait_result != WAIT_OBJECT_0) {
        DWORD error = wait_result == WAIT_FAILED
            ? GetLastError()
            : ERROR_GEN_FAILURE;
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
        DeleteFileW(manifest_path);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not wait for the LtMAO batch operation",
            python_path,
            error
        );
        return 1;
    }

    DWORD child_exit_code = 1;
    if (!GetExitCodeProcess(process.hProcess, &child_exit_code)) {
        DWORD error = GetLastError();
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
        DeleteFileW(manifest_path);
        CloseHandle(mutex);
        show_win32_error(
            L"Could not read the LtMAO batch operation result",
            python_path,
            error
        );
        return 1;
    }

    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    DeleteFileW(manifest_path);
    CloseHandle(mutex);
    return child_exit_code == 0 ? 0 : 1;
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

    int argument_count = 0;
    LPWSTR *arguments = CommandLineToArgvW(
        GetCommandLineW(),
        &argument_count
    );
    if (!arguments) {
        show_win32_error(
            L"Could not parse the LtMAO command line",
            exe_path,
            GetLastError()
        );
        return 1;
    }

    BOOL context_menu_mode = FALSE;
    for (int index = 1; index < argument_count; ++index) {
        if (wcscmp(arguments[index], L"--context-menu") == 0) {
            context_menu_mode = TRUE;
            break;
        }
    }

    if (context_menu_mode) {
        int result = run_context_menu(argument_count, arguments, exe_path);
        LocalFree(arguments);
        return result;
    }
    LocalFree(arguments);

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
