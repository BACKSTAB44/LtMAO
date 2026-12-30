#define _WIN32_WINNT 0x0A00
#define COBJMACROS

#include <windows.h>
#include <shobjidl.h>
#include <shlobj.h>
#include <exdisp.h>
#include <servprov.h>
#include <shlguid.h>
#include <wchar.h>
#include <shellapi.h>
#include <stdlib.h>
#include <limits.h>

#ifdef _MSC_VER
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "oleaut32.lib")
#pragma comment(lib, "uuid.lib")
#endif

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


static void show_already_running_warning(void) {
    MessageBoxW(
        NULL,
        L"Another LtMAO window is already running.\n\n"
        L"Only one instance can be open at a time. Close the existing "
        L"window before launching LtMAO again.",
        L"LtMAO already running",
        MB_OK | MB_ICONWARNING | MB_SETFOREGROUND
    );
}

static void release_gui_instance_mutex(HANDLE mutex) {
    if (mutex) {
        ReleaseMutex(mutex);
        CloseHandle(mutex);
    }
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


/*
 * The number of items selected in one Explorer view, or 0 when the file that
 * was clicked is not among them (another window or tab).
 */
static int count_in_view(IDispatch *dispatch, const wchar_t *source) {
    IServiceProvider *provider = NULL;
    IShellBrowser *browser = NULL;
    IShellView *view = NULL;
    IFolderView2 *folder = NULL;
    IShellItemArray *selection = NULL;
    int count = 0;
    BOOL found = FALSE;

    if (
        SUCCEEDED(IDispatch_QueryInterface(
            dispatch, &IID_IServiceProvider, (void **)&provider)) &&
        SUCCEEDED(IServiceProvider_QueryService(
            provider, &SID_STopLevelBrowser, &IID_IShellBrowser,
            (void **)&browser)) &&
        SUCCEEDED(IShellBrowser_QueryActiveShellView(browser, &view)) &&
        SUCCEEDED(IShellView_QueryInterface(
            view, &IID_IFolderView2, (void **)&folder)) &&
        SUCCEEDED(IFolderView2_ItemCount(folder, SVGIO_SELECTION, &count)) &&
        count > 0 &&
        SUCCEEDED(IFolderView2_GetSelection(folder, FALSE, &selection))
    ) {
        /* Each path is a call into Explorer, so do not search for ever. */
        for (int index = 0; !found && index < count && index < 256; ++index) {
            IShellItem *item = NULL;
            wchar_t *path = NULL;
            if (FAILED(IShellItemArray_GetItemAt(selection, index, &item))) {
                break;
            }
            if (SUCCEEDED(IShellItem_GetDisplayName(
                    item, SIGDN_FILESYSPATH, &path))) {
                found = _wcsicmp(path, source) == 0;
                CoTaskMemFree(path);
            }
            IShellItem_Release(item);
        }
    }

    if (selection) IShellItemArray_Release(selection);
    if (folder) IFolderView2_Release(folder);
    if (view) IShellView_Release(view);
    if (browser) IShellBrowser_Release(browser);
    if (provider) IServiceProvider_Release(provider);
    return found ? count : 0;
}

/*
 * How many files the command was run on, asked from the Explorer window (or
 * desktop) it came from. 0 means unknown, for example in another file manager.
 */
static int explorer_selection_count(HWND owner, const wchar_t *source) {
    IShellWindows *windows = NULL;
    int count = 0;

    if (!owner || FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) {
        return 0;
    }
    if (SUCCEEDED(CoCreateInstance(
            &CLSID_ShellWindows, NULL, CLSCTX_ALL,
            &IID_IShellWindows, (void **)&windows))) {
        wchar_t class_name[32] = L"";
        GetClassNameW(owner, class_name, 32);

        if (wcscmp(class_name, L"Progman") == 0 ||
            wcscmp(class_name, L"WorkerW") == 0) {
            VARIANT empty;
            VariantInit(&empty);
            long handle = 0;
            IDispatch *dispatch = NULL;
            if (IShellWindows_FindWindowSW(
                    windows, &empty, &empty, SWC_DESKTOP, &handle,
                    SWFO_NEEDDISPATCH, &dispatch) == S_OK && dispatch) {
                count = count_in_view(dispatch, source);
                IDispatch_Release(dispatch);
            }
        } else {
            long total = 0;
            IShellWindows_get_Count(windows, &total);
            /* Tabs share one window handle, so keep looking after a miss. */
            for (long index = 0; !count && index < total; ++index) {
                VARIANT position;
                VariantInit(&position);
                position.vt = VT_I4;
                position.lVal = index;
                IDispatch *dispatch = NULL;
                if (IShellWindows_Item(windows, position, &dispatch) != S_OK ||
                    !dispatch) {
                    continue;
                }
                IWebBrowserApp *app = NULL;
                if (SUCCEEDED(IDispatch_QueryInterface(
                        dispatch, &IID_IWebBrowserApp, (void **)&app))) {
                    SHANDLE_PTR handle = 0;
                    if (SUCCEEDED(IWebBrowserApp_get_HWND(app, &handle)) &&
                        (HWND)handle == owner) {
                        count = count_in_view(dispatch, source);
                    }
                    IWebBrowserApp_Release(app);
                }
                IDispatch_Release(dispatch);
            }
        }
        IShellWindows_Release(windows);
    }
    CoUninitialize();
    return count;
}

static int queued_file_count(const wchar_t *queue_path) {
    HANDLE queue = CreateFileW(
        queue_path,
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_TEMPORARY,
        NULL
    );
    if (queue == INVALID_HANDLE_VALUE) {
        return 0;
    }

    int lines = 0;
    char buffer[4096];
    DWORD read = 0;
    while (ReadFile(queue, buffer, sizeof(buffer), &read, NULL) && read > 0) {
        for (DWORD index = 0; index < read; ++index) {
            if (buffer[index] == '\n') {
                ++lines;
            }
        }
    }
    CloseHandle(queue);
    return lines;
}

static void wait_for_queue_quiet(const wchar_t *queue_path, int expected) {
    /*
     * This is only a debounce, not a lock or stale-session detector.
     * A separate leader mutex owns the queue for the entire batch lifecycle,
     * so no second process can replace/finalize it while this leader waits.
     *
     * Explorer starts one launcher per selected file. When the number of files
     * is known, stop as soon as all have arrived (at once for a single file);
     * otherwise stop when no new one has arrived for a moment.
     */
    ULONGLONG quiet_ms = expected > 1 ? 500 : 150;
    ULONGLONG started = GetTickCount64();
    ULONGLONG last_change = started;
    ULONGLONG last_write = file_last_write_ticks(queue_path);

    while (GetTickCount64() - started < 10000) {
        if (expected > 0 && queued_file_count(queue_path) >= expected) {
            break;
        }
        Sleep(10);
        ULONGLONG now = GetTickCount64();
        ULONGLONG current_write = file_last_write_ticks(queue_path);
        if (current_write && current_write != last_write) {
            last_write = current_write;
            last_change = now;
        }
        if (now - last_change >= quiet_ms) {
            break;
        }
    }
}

static int launch_context_manifest(
    const wchar_t *root_dir,
    const wchar_t *tool,
    const wchar_t *manifest_path
) {
    wchar_t python_path[PATH_CAP];
    wchar_t cli_path[PATH_CAP];
    wchar_t child_command[PATH_CAP * 3];

    if (
        !join_path(python_path, PATH_CAP, root_dir, L"cpy\\python.exe") ||
        !join_path(cli_path, PATH_CAP, root_dir, L"src\\cli.py")
    ) {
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
        show_win32_error(
            L"Could not start the LtMAO batch operation",
            python_path,
            GetLastError()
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
        show_win32_error(
            L"Could not read the LtMAO batch operation result",
            python_path,
            error
        );
        return 1;
    }

    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return child_exit_code == 0 ? 0 : 1;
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

    wchar_t queue_mutex_name[512];
    wchar_t leader_mutex_name[512];
    wchar_t queue_path[PATH_CAP];
    wchar_t temp_directory[PATH_CAP];

    /*
     * v2 uses a separate queue namespace so an already-running older launcher
     * cannot move or reset a queue owned by this implementation.
     */
    if (
        _snwprintf_s(
            queue_mutex_name,
            sizeof(queue_mutex_name) / sizeof(queue_mutex_name[0]),
            _TRUNCATE,
            L"Local\\LtMAO.ContextBatch.v2.Queue.%ls.%p",
            tool,
            owner_window
        ) < 0 ||
        _snwprintf_s(
            leader_mutex_name,
            sizeof(leader_mutex_name) / sizeof(leader_mutex_name[0]),
            _TRUNCATE,
            L"Local\\LtMAO.ContextBatch.v2.Leader.%ls.%p",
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
            L"%lsLtMAO_ContextBatch_v2_%ls_%p.txt",
            temp_directory,
            tool,
            owner_window
        ) < 0
    ) {
        show_error(L"The context-menu batch path is too long.", temp_directory);
        return 1;
    }

    HANDLE queue_mutex = CreateMutexW(NULL, FALSE, queue_mutex_name);
    if (!queue_mutex) {
        show_win32_error(
            L"Could not create the context-menu batch queue lock",
            queue_mutex_name,
            GetLastError()
        );
        return 1;
    }

    HANDLE leader_mutex = CreateMutexW(NULL, FALSE, leader_mutex_name);
    if (!leader_mutex) {
        DWORD error = GetLastError();
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not create the context-menu batch leader lock",
            leader_mutex_name,
            error
        );
        return 1;
    }

    if (!acquire_mutex(queue_mutex, 5000)) {
        DWORD error = GetLastError();
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not acquire the context-menu batch queue lock",
            queue_mutex_name,
            error
        );
        return 1;
    }

    /*
     * Exactly one process owns the leader mutex until its queue is empty and
     * it is ready to exit. Other Explorer activations only append. If a leader
     * crashes, WAIT_ABANDONED transfers ownership to the next activation;
     * already-queued, not-yet-consumed paths remain available for recovery.
     */
    DWORD leader_wait = WaitForSingleObject(leader_mutex, 0);
    BOOL leader = (
        leader_wait == WAIT_OBJECT_0 ||
        leader_wait == WAIT_ABANDONED
    );
    if (!leader && leader_wait != WAIT_TIMEOUT) {
        DWORD error = GetLastError();
        ReleaseMutex(queue_mutex);
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not elect a context-menu batch leader",
            leader_mutex_name,
            error
        );
        return 1;
    }

    size_t source_length = wcslen(source);
    if (source_length > INT_MAX) {
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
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
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not encode the selected file path",
            source,
            error
        );
        return 1;
    }

    char *line = (char *)malloc((size_t)utf8_length + 1);
    if (!line) {
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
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
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not encode the selected file path",
            source,
            error
        );
        return 1;
    }
    line[utf8_length] = '\n';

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
        free(line);
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not create the context-menu file queue",
            queue_path,
            error
        );
        return 1;
    }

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
        DWORD error = write_ok ? ERROR_WRITE_FAULT : GetLastError();
        CloseHandle(queue);
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not queue the selected file",
            queue_path,
            error
        );
        return 1;
    }

    if (!FlushFileBuffers(queue)) {
        DWORD error = GetLastError();
        CloseHandle(queue);
        ReleaseMutex(queue_mutex);
        if (leader) {
            ReleaseMutex(leader_mutex);
        }
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        show_win32_error(
            L"Could not flush the context-menu file queue",
            queue_path,
            error
        );
        return 1;
    }

    CloseHandle(queue);
    ReleaseMutex(queue_mutex);

    /* Non-leaders have finished after one append; they never start Python. */
    if (!leader) {
        CloseHandle(leader_mutex);
        CloseHandle(queue_mutex);
        return 0;
    }

    int expected = explorer_selection_count(owner_window, source);

    int overall_result = 0;
    for (;;) {
        /*
         * If the queue is empty after the previous child exits, release the
         * leader mutex while still holding the queue mutex. This makes the
         * empty-check + leader handoff atomic with respect to new activations.
         */
        if (!acquire_mutex(queue_mutex, 5000)) {
            DWORD error = GetLastError();
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not inspect the context-menu batch queue",
                queue_path,
                error
            );
            return 1;
        }

        queue = CreateFileW(
            queue_path,
            GENERIC_READ,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            NULL,
            OPEN_ALWAYS,
            FILE_ATTRIBUTE_TEMPORARY,
            NULL
        );
        if (queue == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not open the context-menu batch queue",
                queue_path,
                error
            );
            return 1;
        }

        LARGE_INTEGER queue_size;
        if (!GetFileSizeEx(queue, &queue_size)) {
            DWORD error = GetLastError();
            CloseHandle(queue);
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not inspect the context-menu batch queue",
                queue_path,
                error
            );
            return 1;
        }
        CloseHandle(queue);

        if (queue_size.QuadPart == 0) {
            ReleaseMutex(leader_mutex);
            ReleaseMutex(queue_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            return overall_result;
        }
        ReleaseMutex(queue_mutex);

        wait_for_queue_quiet(queue_path, expected);
        expected = 0;    /* later arrivals are not part of that selection */

        if (!acquire_mutex(queue_mutex, 5000)) {
            DWORD error = GetLastError();
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not finalize the context-menu file selection",
                queue_path,
                error
            );
            return 1;
        }

        queue = CreateFileW(
            queue_path,
            GENERIC_READ,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            NULL,
            OPEN_ALWAYS,
            FILE_ATTRIBUTE_TEMPORARY,
            NULL
        );
        if (queue == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not reopen the context-menu batch queue",
                queue_path,
                error
            );
            return 1;
        }

        if (!GetFileSizeEx(queue, &queue_size)) {
            DWORD error = GetLastError();
            CloseHandle(queue);
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not inspect the context-menu batch queue",
                queue_path,
                error
            );
            return 1;
        }
        CloseHandle(queue);

        if (queue_size.QuadPart == 0) {
            ReleaseMutex(leader_mutex);
            ReleaseMutex(queue_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            return overall_result;
        }

        wchar_t manifest_path[PATH_CAP];
        if (!GetTempFileNameW(temp_directory, L"ltm", 0, manifest_path)) {
            DWORD error = GetLastError();
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not create the context-menu batch manifest",
                temp_directory,
                error
            );
            return 1;
        }

        /*
         * The elected leader snapshots and clears the persistent queue while
         * holding queue_mutex. The shared queue path is never renamed or
         * removed, so appenders cannot observe a missing file and no other
         * finalizer can consume the same selection.
         */
        if (!CopyFileW(queue_path, manifest_path, FALSE)) {
            DWORD error = GetLastError();
            DeleteFileW(manifest_path);
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not copy the context-menu batch manifest",
                queue_path,
                error
            );
            return 1;
        }

        HANDLE queue_writer = CreateFileW(
            queue_path,
            GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            NULL,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_TEMPORARY,
            NULL
        );
        if (queue_writer == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            DeleteFileW(manifest_path);
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not reset the context-menu file queue",
                queue_path,
                error
            );
            return 1;
        }

        LARGE_INTEGER beginning = {0};
        if (
            !SetFilePointerEx(queue_writer, beginning, NULL, FILE_BEGIN) ||
            !SetEndOfFile(queue_writer)
        ) {
            DWORD error = GetLastError();
            CloseHandle(queue_writer);
            DeleteFileW(manifest_path);
            ReleaseMutex(queue_mutex);
            ReleaseMutex(leader_mutex);
            CloseHandle(leader_mutex);
            CloseHandle(queue_mutex);
            show_win32_error(
                L"Could not reset the context-menu file queue",
                queue_path,
                error
            );
            return 1;
        }
        CloseHandle(queue_writer);
        ReleaseMutex(queue_mutex);

        if (launch_context_manifest(root_dir, tool, manifest_path) != 0) {
            overall_result = 1;
        }
        DeleteFileW(manifest_path);
        /* Any late arrivals are still queued and are handled by this leader. */
    }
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
            L"cpy\\python314.dll"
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

    /*
     * Keep the migration branch runnable before its CPython 3.14 runtime is
     * published. Prefer Python 3.14 whenever it exists; use Python 3.13 only
     * as a temporary fallback for the branch's inherited runtime. Once cpy/
     * is rebuilt, only python314.dll is present and this takes the fast path.
     */
    DWORD python_dll_attributes = GetFileAttributesW(python_dll_path);
    if (
        python_dll_attributes == INVALID_FILE_ATTRIBUTES ||
        (python_dll_attributes & FILE_ATTRIBUTE_DIRECTORY)
    ) {
        if (!join_path(
                python_dll_path,
                PATH_CAP,
                exe_path,
                L"cpy\\python313.dll"
            )) {
            show_error(
                L"The LtMAO installation path is too long.",
                exe_path
            );
            return 1;
        }
        python_dll_attributes = GetFileAttributesW(python_dll_path);
        if (
            python_dll_attributes == INVALID_FILE_ATTRIBUTES ||
            (python_dll_attributes & FILE_ATTRIBUTE_DIRECTORY)
        ) {
            show_error(
                L"No supported bundled Python runtime was found "
                L"(python314.dll or python313.dll).",
                python_dir
            );
            return 1;
        }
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
     * Context-menu activations returned above and remain independent for
     * multi-file Explorer operations. Only the normal GUI gets this lock.
     * Local\\ scopes it to the current Windows logon session.
     */
    SetLastError(ERROR_SUCCESS);
    HANDLE gui_instance_mutex = CreateMutexW(
        NULL,
        TRUE,
        L"Local\\BACKSTAB44.LtMAO.GUI"
    );
    DWORD mutex_status = GetLastError();

    if (!gui_instance_mutex) {
        if (mutex_status == ERROR_ACCESS_DENIED) {
            show_already_running_warning();
        } else {
            show_win32_error(
                L"Could not check whether LtMAO is already running",
                L"Local\\BACKSTAB44.LtMAO.GUI",
                mutex_status
            );
        }
        return 1;
    }

    if (mutex_status == ERROR_ALREADY_EXISTS) {
        show_already_running_warning();
        CloseHandle(gui_instance_mutex);
        return 0;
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
        release_gui_instance_mutex(gui_instance_mutex);
        return 1;
    }

    DLL_DIRECTORY_COOKIE python_cookie = AddDllDirectory(python_dir);
    if (!python_cookie) {
        show_win32_error(
            L"Could not register the bundled Python DLL directory",
            python_dir,
            GetLastError()
        );
        release_gui_instance_mutex(gui_instance_mutex);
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
        release_gui_instance_mutex(gui_instance_mutex);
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
            L"Could not load the bundled Python runtime",
            python_dll_path,
            error
        );
        release_gui_instance_mutex(gui_instance_mutex);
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
        release_gui_instance_mutex(gui_instance_mutex);
        return 1;
    }

    /*
     * Run the GUI inside this LtMAO.exe process. argv[0] deliberately points
     * to the bundled pythonw.exe so sys.executable and the existing portable
     * runtime detection remain unchanged. The real Windows image/process,
     * including its Task Manager identity and icon, is still LtMAO.exe.
     *
     * The selected python314._pth or python313._pth beside the runtime DLL
     * supplies the isolated module paths.
     */
    wchar_t *python_argv[] = {
        python_path,
        gui_path
    };
    int result = py_main(2, python_argv);

    release_gui_instance_mutex(gui_instance_mutex);
    FreeLibrary(python_dll);
    RemoveDllDirectory(pyside_cookie);
    RemoveDllDirectory(python_cookie);
    return result;
}
