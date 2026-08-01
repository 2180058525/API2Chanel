#pragma once
#include <windows.h>

typedef LPVOID(WINAPI* TransportLocalAllocFn)(DWORD uFlags, size_t uBytes);
typedef LPVOID(WINAPI* TransportLocalFreeFn)(LPVOID hMem);

CHAR* TransportBase64Encode(const BYTE* data, ULONG size, TransportLocalAllocFn localAlloc);
BYTE* TransportBase64Decode(const CHAR* encoded, ULONG* outSize, TransportLocalAllocFn localAlloc, TransportLocalFreeFn localFree);

CHAR* TransportJsonExtractString(const CHAR* json, const CHAR* key, TransportLocalAllocFn localAlloc);
CHAR* TransportJsonExtractStringInRange(const CHAR* start, const CHAR* limit, const CHAR* key, TransportLocalAllocFn localAlloc);
int TransportJsonExtractInt(const CHAR* json, const CHAR* key, int defaultValue);
CHAR* TransportJsonDecodeStringRange(const CHAR* start, const CHAR* end, TransportLocalAllocFn localAlloc);
CHAR* TransportJsonUnescapeString(const CHAR* value, TransportLocalAllocFn localAlloc);
BOOL TransportJsonAppendEscaped(CHAR* out, ULONG outSize, ULONG* offset, const CHAR* value);
BOOL TransportIsJsonWhitespace(CHAR c);
