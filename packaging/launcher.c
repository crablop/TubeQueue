/* Finds Python 3.10+ and uses it to run the app stored inside this same .exe file. */
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <wchar.h>

static wchar_t best[MAX_PATH * 2];
static int best_minor = 9;

/* Look for <base>\<prefix>3NN...\pythonw.exe and keep the newest 64-bit version. */
static void look(const wchar_t *variable, const wchar_t *folder, const wchar_t *prefix, int dotted) {
    wchar_t base[MAX_PATH], pattern[MAX_PATH * 2], exe[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(variable, base, MAX_PATH);
    if (!n || n >= MAX_PATH) return;
    _snwprintf(pattern, MAX_PATH * 2 - 1, L"%ls%ls\\%ls3*", base, folder, prefix);
    pattern[MAX_PATH * 2 - 1] = 0;
    WIN32_FIND_DATAW found;
    HANDLE search = FindFirstFileW(pattern, &found);
    if (search == INVALID_HANDLE_VALUE) return;
    do {
        const wchar_t *digits = found.cFileName + wcslen(prefix) + (dotted ? 2 : 1);
        int minor = _wtoi(digits);
        if (!(found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || minor <= best_minor) continue;
        if (wcsstr(found.cFileName, L"-32") || wcsstr(found.cFileName, L"-arm")) continue;
        _snwprintf(exe, MAX_PATH * 2 - 1, L"%ls%ls\\%ls\\pythonw.exe", base, folder, found.cFileName);
        exe[MAX_PATH * 2 - 1] = 0;
        if (GetFileAttributesW(exe) == INVALID_FILE_ATTRIBUTES) continue;
        wcscpy(best, exe);
        best_minor = minor;
    } while (FindNextFileW(search, &found));
    FindClose(search);
}

int WINAPI wWinMain(HINSTANCE a, HINSTANCE b, PWSTR c, int d) {
    wchar_t self[MAX_PATH * 2], command[MAX_PATH * 5];
    DWORD n = GetModuleFileNameW(NULL, self, MAX_PATH * 2);
    (void)a; (void)b; (void)c; (void)d;
    if (n && n < MAX_PATH * 2) {
        look(L"LOCALAPPDATA", L"\\Programs\\Python", L"Python", 0);
        look(L"ProgramFiles", L"", L"Python", 0);
        look(L"LOCALAPPDATA", L"\\Python", L"pythoncore-", 1);
        if (!best[0]) SearchPathW(NULL, L"pyw.exe", NULL, MAX_PATH * 2, best, NULL);
        if (best[0]) {
            STARTUPINFOW start = {0};
            PROCESS_INFORMATION process;
            start.cb = sizeof start;
            _snwprintf(command, MAX_PATH * 5 - 1, L"\"%ls\" \"%ls\"", best, self);
            command[MAX_PATH * 5 - 1] = 0;
            if (CreateProcessW(best, command, NULL, NULL, FALSE, 0, NULL, NULL, &start, &process)) {
                CloseHandle(process.hThread);
                CloseHandle(process.hProcess);
                return 0;
            }
        }
    }
    if (MessageBoxW(NULL, L"TubeQueue needs Python, which is free.\n\n"
                    L"Install it from python.org, then open TubeQueue again.\n\n"
                    L"Open the Python download page now?", L"TubeQueue", MB_YESNO | MB_ICONINFORMATION) == IDYES)
        ShellExecuteW(NULL, L"open", L"https://www.python.org/downloads/windows/", NULL, NULL, SW_SHOWNORMAL);
    return 1;
}
