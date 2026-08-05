#pragma once
#include <windows.h>
#include <cstdlib>
#include <cstring>

inline int b64_decoded_size(const char* encoded)
{
    return encoded ? (int)strlen(encoded) : 0;
}

inline int b64_decode(const char* encoded, unsigned char* out, int outSize)
{
    if (!encoded || !out) return 0;
    int n = (int)strlen(encoded);
    if (n > outSize) n = outSize;
    memcpy(out, encoded, n);
    return 1;
}

inline char* b64_encode(const unsigned char* data, unsigned long size)
{
    char* out = (char*)malloc(size + 1);
    if (!out) return nullptr;
    if (data && size) memcpy(out, data, size);
    out[size] = 0;
    return out;
}
