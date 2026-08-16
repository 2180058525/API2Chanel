#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#ifndef _snprintf
#define _snprintf std::snprintf
#endif
#ifndef _vsnprintf
#define _vsnprintf std::vsnprintf
#endif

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
using SIZE_T = size_t;
using UINT = unsigned int;
using HLOCAL = LPVOID;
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
#define FILE_ATTRIBUTE_TEMPORARY 0x00000100
#define WAIT_OBJECT_0 0
#define FILE_BEGIN 0
#define GENERIC_READ 0x80000000
#define GENERIC_WRITE 0x40000000
#define CREATE_NEW 1
#define MAX_PATH 260
#define MAXDWORD 0xffffffffUL

struct LARGE_INTEGER {
    LONGLONG QuadPart;
};

union ULARGE_INTEGER {
    struct {
        DWORD LowPart;
        DWORD HighPart;
    };
    ULONGLONG QuadPart;
};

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
inline ULONGLONG GetTickCount64() { return 0; }
inline BOOL ResetEvent(HANDLE) { return TRUE; }

extern "C" {
WINBASEAPI LPVOID WINAPI LocalAlloc(DWORD, size_t);
WINBASEAPI LPVOID WINAPI LocalReAlloc(LPVOID, size_t, DWORD);
WINBASEAPI LPVOID WINAPI LocalFree(LPVOID);
WINBASEAPI HMODULE WINAPI LoadLibraryA(LPCSTR);
WINBASEAPI FARPROC WINAPI GetProcAddress(HMODULE, LPCSTR);
WINBASEAPI DWORD WINAPI GetLastError();
WINBASEAPI DWORD WINAPI GetCurrentProcessId();
WINBASEAPI void WINAPI OutputDebugStringA(LPCSTR);
WINBASEAPI DWORD WINAPI GetTempPathA(DWORD, CHAR*);
WINBASEAPI HANDLE WINAPI CreateFileA(
    LPCSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE
);
WINBASEAPI BOOL WINAPI CloseHandle(HANDLE);
WINBASEAPI BOOL WINAPI DeleteFileA(LPCSTR);
WINBASEAPI BOOL WINAPI ReadFile(HANDLE, LPVOID, DWORD, LPDWORD, LPVOID);
WINBASEAPI BOOL WINAPI WriteFile(HANDLE, const void*, DWORD, LPDWORD, LPVOID);
WINBASEAPI BOOL WINAPI SetFilePointerEx(HANDLE, LARGE_INTEGER, LARGE_INTEGER*, DWORD);
WINBASEAPI BOOL WINAPI GetFileSizeEx(HANDLE, LARGE_INTEGER*);
WINBASEAPI BOOL WINAPI FlushFileBuffers(HANDLE);
WINBASEAPI void WINAPI GetSystemTime(SYSTEMTIME*);
WINBASEAPI BOOL WINAPI SystemTimeToFileTime(const SYSTEMTIME*, FILETIME*);
WINBASEAPI BOOL WINAPI FileTimeToSystemTime(const FILETIME*, SYSTEMTIME*);
}

inline void WaitMaskWithEvent(HANDLE, ULONG, ULONG, ULONG) {}
