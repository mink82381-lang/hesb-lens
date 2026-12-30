/* HESB Lens.exe: starts HESB Lens with the Python beside it, with its own name and icon and without a black window.
   It lies in runtime\, so that Python and its files are found as they are for python.exe. build.sh makes it. */
#include <windows.h>
#include <wchar.h>

static int problem(const wchar_t *text) {
    MessageBoxW(NULL, text, L"HESB Lens", MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE self, HINSTANCE before, LPWSTR line, int show) {
    wchar_t folder[32768];
    DWORD n = GetModuleFileNameW(NULL, folder, 32768);
    if (!n || n >= 32768) return problem(L"HESB Lens cannot find its folder.");
    for (int up = 0; up < 2; up++) {  /* ...\runtime\HESB Lens.exe -> ... */
        wchar_t *cut = wcsrchr(folder, L'\\');
        if (!cut) return problem(L"HESB Lens cannot find its folder.");
        *cut = 0;
    }
    if (!SetCurrentDirectoryW(folder)) return problem(L"HESB Lens cannot open its folder.");
    HMODULE python = LoadLibraryW(L"python312.dll");
    int (*run)(int, wchar_t **) = python ? (int (*)(int, wchar_t **))(void *)GetProcAddress(python, "Py_Main") : NULL;
    if (!run) return problem(L"A part of HESB Lens is missing. Install HESB Lens again. Your bills stay.");
    /* -E and -s: another Python on this computer must not change anything */
    wchar_t *args[] = {__wargv[0], L"-E", L"-s", L"-m", L"hesb_lens", NULL};
    return run(5, args);
}
