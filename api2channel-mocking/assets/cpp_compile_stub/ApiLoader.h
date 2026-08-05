#pragma once
#include <windows.h>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>

struct SYSMODULES {
    HMODULE Kernel32;
    HMODULE Ntdll;
    HMODULE Iphlpapi;
    HMODULE Advapi32;
    HMODULE Msvcrt;
    HMODULE Ws2_32;
};

struct ApiWinStub {
    int (*snprintf)(char*, size_t, const char*, ...);
    int (*vsnprintf)(char*, size_t, const char*, va_list);
    void (*GetSystemTimeAsFileTime)(FILETIME*);
    void (*GetLocalTime)(SYSTEMTIME*);
    HANDLE (*CreateFileA)(LPCSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE);
    BOOL (*WriteFile)(HANDLE, LPCSTR, DWORD, DWORD*, LPVOID);
    BOOL (*ReadFile)(HANDLE, LPVOID, DWORD, DWORD*, LPVOID);
    DWORD (*GetCurrentDirectoryA)(DWORD, CHAR*);
    BOOL (*DeleteFileA)(LPCSTR);
    LPVOID (*LocalAlloc)(DWORD, size_t);
    LPVOID (*LocalReAlloc)(LPVOID, size_t, DWORD);
    LPVOID (*LocalFree)(LPVOID);
    HMODULE (*LoadLibraryA)(LPCSTR);
    FARPROC (*GetProcAddress)(HMODULE, LPCSTR);
    DWORD (*GetLastError)();
    DWORD (*GetTickCount)();
    void (*Sleep)(DWORD);
    DWORD (*WaitForSingleObject)(HANDLE, DWORD);
    BOOL (*ResetEvent)(HANDLE);
};

struct ApiNtStub {
    void (*NtClose)(HANDLE);
};

extern ApiWinStub* ApiWin;
extern ApiNtStub* ApiNt;
extern SYSMODULES* SysModules;
