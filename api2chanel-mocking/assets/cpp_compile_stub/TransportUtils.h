#pragma once
#include <windows.h>

typedef HLOCAL(WINAPI* TransportLocalAllocFn)(UINT uFlags, SIZE_T uBytes);
typedef HLOCAL(WINAPI* TransportLocalFreeFn)(HLOCAL hMem);

enum TransportJsonType {
    TRANSPORT_JSON_NULL = 0,
    TRANSPORT_JSON_BOOL,
    TRANSPORT_JSON_NUMBER,
    TRANSPORT_JSON_STRING,
    TRANSPORT_JSON_OBJECT,
    TRANSPORT_JSON_ARRAY
};

struct TransportJsonValue {
    TransportJsonType Type;
    CHAR* Key;
    CHAR* StringValue;
    BOOL BoolValue;
    TransportJsonValue* Child;
    TransportJsonValue* Next;
    ULONG ChildCount;
};

struct TransportJsonDocument {
    TransportJsonValue* Root;
    ULONG ErrorOffset;
    const CHAR* Error;
    TransportLocalFreeFn Free;
    void* Allocations;
};

TransportJsonDocument* TransportJsonParse(const BYTE* data, ULONG size, TransportLocalAllocFn localAlloc, TransportLocalFreeFn localFree);
TransportJsonDocument* TransportJsonParsePackedString(const BYTE* data, ULONG size, TransportLocalAllocFn localAlloc, TransportLocalFreeFn localFree);
void TransportJsonFree(TransportJsonDocument* document);

TransportJsonValue* TransportJsonObjectGet(const TransportJsonValue* object, const CHAR* key);
TransportJsonValue* TransportJsonArrayGet(const TransportJsonValue* array, ULONG index);
TransportJsonValue* TransportJsonGetPath(const TransportJsonValue* root, const CHAR* path);
const CHAR* TransportJsonObjectGetString(const TransportJsonValue* object, const CHAR* key);
const CHAR* TransportJsonPathGetString(const TransportJsonValue* root, const CHAR* path);
BOOL TransportJsonObjectGetBool(const TransportJsonValue* object, const CHAR* key, BOOL* output);
BOOL TransportJsonObjectGetInt64(const TransportJsonValue* object, const CHAR* key, LONGLONG* output);
ULONG TransportJsonArraySize(const TransportJsonValue* array);
const CHAR* TransportJsonGetString(const TransportJsonValue* value);
const CHAR* TransportJsonGetNumber(const TransportJsonValue* value);
BOOL TransportJsonGetBool(const TransportJsonValue* value, BOOL* output);
BOOL TransportJsonGetInt64(const TransportJsonValue* value, LONGLONG* output);
BOOL TransportJsonIsNull(const TransportJsonValue* value);

CHAR* TransportBase64Encode(const BYTE* data, ULONG size, TransportLocalAllocFn localAlloc);
BYTE* TransportBase64Decode(const CHAR* encoded, ULONG* outSize, TransportLocalAllocFn localAlloc, TransportLocalFreeFn localFree);
CHAR* TransportBase64UrlEncode(const BYTE* data, ULONG size, TransportLocalAllocFn localAlloc);
CHAR* TransportUrlEncode(const CHAR* value, TransportLocalAllocFn localAlloc);

ULONG TransportStringLength(const CHAR* value);
CHAR* TransportStringCopy(const CHAR* value, TransportLocalAllocFn localAlloc);
BOOL TransportStringEqual(const CHAR* left, const CHAR* right);
BOOL TransportStringStartsWith(const CHAR* value, const CHAR* prefix);

CHAR* TransportJsonExtractString(const CHAR* json, const CHAR* key, TransportLocalAllocFn localAlloc);
CHAR* TransportJsonExtractStringInRange(const CHAR* start, const CHAR* limit, const CHAR* key, TransportLocalAllocFn localAlloc);
int TransportJsonExtractInt(const CHAR* json, const CHAR* key, int defaultValue);
CHAR* TransportJsonDecodeStringRange(const CHAR* start, const CHAR* end, TransportLocalAllocFn localAlloc);
CHAR* TransportJsonUnescapeString(const CHAR* value, TransportLocalAllocFn localAlloc);
CHAR* TransportJsonEscapeString(const CHAR* value, TransportLocalAllocFn localAlloc);
BOOL TransportJsonAppendEscaped(CHAR* out, ULONG outSize, ULONG* offset, const CHAR* value);
BOOL TransportIsJsonWhitespace(CHAR c);
