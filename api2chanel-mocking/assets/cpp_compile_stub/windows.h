#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#ifndef NULL
#define NULL 0
#endif

#define WINAPI
#define WINBASEAPI
#define override override

using BOOL = int;
using BYTE = unsigned char;
using WORD = unsigned short;
using DWORD = unsigned long;
using DWORD_PTR = unsigned long long;
using ULONG = unsigned long;
using ULONGLONG = unsigned long long;
using LONG = long;
using LONGLONG = long long;
using CHAR = char;
using LPCSTR = const char*;
using LPVOID = void*;
using LPDWORD = DWORD*;
using HANDLE = void*;
using HMODULE = void*;
using FARPROC = void*;

#ifndef TRUE
#define TRUE 1
#endif
#ifndef FALSE
#define FALSE 0
#endif

#define LPTR 0x0040
#define LMEM_FIXED 0x0000
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define FILE_APPEND_DATA 0x0004
#define FILE_SHARE_READ 0x00000001
#define FILE_SHARE_WRITE 0x00000002
#define OPEN_ALWAYS 4
#define FILE_ATTRIBUTE_NORMAL 0x00000080
#define WAIT_OBJECT_0 0

struct FILETIME {
    DWORD dwLowDateTime;
    DWORD dwHighDateTime;
};

struct SYSTEMTIME {
    WORD wYear;
    WORD wMonth;
    WORD wDayOfWeek;
    WORD wDay;
    WORD wHour;
    WORD wMinute;
    WORD wSecond;
    WORD wMilliseconds;
};

inline DWORD WaitForSingleObject(HANDLE, DWORD) { return 0; }
inline void Sleep(DWORD) {}
inline DWORD GetTickCount() { return 0; }
inline BOOL ResetEvent(HANDLE) { return TRUE; }

extern "C" {
WINBASEAPI LPVOID WINAPI LocalAlloc(DWORD, size_t);
WINBASEAPI LPVOID WINAPI LocalReAlloc(LPVOID, size_t, DWORD);
WINBASEAPI LPVOID WINAPI LocalFree(LPVOID);
WINBASEAPI HMODULE WINAPI LoadLibraryA(LPCSTR);
WINBASEAPI FARPROC WINAPI GetProcAddress(HMODULE, LPCSTR);
WINBASEAPI DWORD WINAPI GetLastError();
}
