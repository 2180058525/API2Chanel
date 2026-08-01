#pragma once
#include <windows.h>
#include <cstring>
#include <cstdlib>

inline ULONG StrLenA(const CHAR* s) { return s ? (ULONG)strlen(s) : 0; }
inline int StrCmpA(const CHAR* a, const CHAR* b) { return strcmp(a ? a : "", b ? b : ""); }
inline CHAR* StrChrA(CHAR* s, CHAR c) { return s ? strchr(s, c) : NULL; }
inline ULONG GenerateRandom32() { static ULONG x = 0x12345678; x = x * 1103515245 + 12345; return x; }
