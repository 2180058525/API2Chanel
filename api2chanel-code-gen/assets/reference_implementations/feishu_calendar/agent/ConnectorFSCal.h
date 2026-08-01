#pragma once

#include <windows.h>
#include "Connector.h"

// ==================== Debug Logging Macros ====================
// FSCAL_DEBUG is enabled by default to write debug logs to "fscal_debug.log"
// in the agent's running directory.
#define FSCAL_DEBUG

#ifdef FSCAL_DEBUG
	void FSCalLogWrite(const char* level, const char* fmt, ...);

	#define FSCAL_DEBUG_LOG(fmt, ...) FSCalLogWrite("DEBUG", fmt, ##__VA_ARGS__)
	#define FSCAL_INFO(fmt, ...)  FSCalLogWrite("INFO",  fmt, ##__VA_ARGS__)
	#define FSCAL_ERROR(fmt, ...) FSCalLogWrite("ERROR", fmt, ##__VA_ARGS__)
	#define FSCAL_WARN(fmt, ...)  FSCalLogWrite("WARN",  fmt, ##__VA_ARGS__)
#else
	#define FSCAL_DEBUG_LOG(fmt, ...) ((void)0)
	#define FSCAL_INFO(fmt, ...)      ((void)0)
	#define FSCAL_ERROR(fmt, ...)     ((void)0)
	#define FSCAL_WARN(fmt, ...)      ((void)0)
#endif

// --- WinInet type definitions for dynamic loading ---
typedef LPVOID HINTERNET;
typedef WORD   INTERNET_PORT;

// --- WinInet function prototypes for decltype resolution ---
WINBASEAPI HINTERNET WINAPI InternetOpenA(LPCSTR lpszAgent, DWORD dwAccessType, LPCSTR lpszProxy, LPCSTR lpszProxyBypass, DWORD dwFlags);
WINBASEAPI HINTERNET WINAPI InternetConnectA(HINTERNET hInternet, LPCSTR lpszServerName, INTERNET_PORT nServerPort, LPCSTR lpszUserName, LPCSTR lpszPassword, DWORD dwService, DWORD dwFlags, DWORD_PTR dwContext);
WINBASEAPI HINTERNET WINAPI HttpOpenRequestA(HINTERNET hConnect, LPCSTR lpszVerb, LPCSTR lpszObjectName, LPCSTR lpszVersion, LPCSTR lpszReferrer, LPCSTR *lplpszAcceptTypes, DWORD dwFlags, DWORD_PTR dwContext);
WINBASEAPI BOOL WINAPI HttpSendRequestA(HINTERNET hRequest, LPCSTR lpszHeaders, DWORD dwHeadersLength, LPVOID lpOptional, DWORD dwOptionalLength);
WINBASEAPI BOOL WINAPI InternetSetOptionA(HINTERNET hInternet, DWORD dwOption, LPVOID lpBuffer, DWORD dwBufferLength);
WINBASEAPI BOOL WINAPI InternetQueryOptionA(HINTERNET hInternet, DWORD dwOption, LPVOID lpBuffer, LPDWORD lpdwBufferLength);
WINBASEAPI BOOL WINAPI HttpQueryInfoA(HINTERNET hRequest, DWORD dwInfoLevel, LPVOID lpBuffer, LPDWORD lpdwBufferLength, LPDWORD lpdwIndex);
WINBASEAPI BOOL WINAPI InternetReadFile(HINTERNET hFile, LPVOID lpBuffer, DWORD dwNumberOfBytesToRead, LPDWORD lpdwNumberOfBytesRead);
WINBASEAPI BOOL WINAPI InternetCloseHandle(HINTERNET hInternet);
WINBASEAPI BOOL WINAPI InternetQueryDataAvailable(HINTERNET hFile, LPDWORD lpdwNumberOfBytesAvailable, DWORD dwFlags, DWORD_PTR dwContext);

// --- WinInet constants ---
#define INTERNET_OPEN_TYPE_PRECONFIG  0
#define INTERNET_SERVICE_HTTP         3
#define INTERNET_FLAG_RELOAD          0x80000000
#define INTERNET_FLAG_NO_CACHE_WRITE  0x04000000
#define INTERNET_FLAG_NO_COOKIES      0x00080000
#define INTERNET_FLAG_SECURE          0x00800000
#define INTERNET_OPTION_SECURITY_FLAGS            31
#define SECURITY_FLAG_IGNORE_UNKNOWN_CA           0x00000100
#define SECURITY_FLAG_IGNORE_CERT_CN_INVALID      0x00001000
#define SECURITY_FLAG_IGNORE_CERT_DATE_INVALID    0x00002000
#define SECURITY_FLAG_IGNORE_REVOCATION           0x00000080

#define HTTP_QUERY_STATUS_CODE         19
#define HTTP_QUERY_FLAG_NUMBER         0x20000000

// ProfileGeneric layout — matches the struct the framework compiles for new protocols.
// See AgentConfig.h: for new protocols without a BEACON_XXX branch, the default
// branch creates ProfileGeneric{size, data} where data is the raw profile JSON.
#ifndef PROFILE_FSCAL_GENERIC
#define PROFILE_FSCAL_GENERIC
typedef struct {
	ULONG size;
	BYTE* data;
} ProfileGenericFSCal;
#endif

#define DECL_API(x) decltype(x) * x

struct FSCALFUNC {
	DECL_API(LocalAlloc);
	DECL_API(LocalReAlloc);
	DECL_API(LocalFree);
	DECL_API(LoadLibraryA);
	DECL_API(GetProcAddress);
	DECL_API(GetLastError);

	DECL_API(InternetOpenA);
	DECL_API(InternetConnectA);
	DECL_API(HttpOpenRequestA);
	DECL_API(HttpSendRequestA);
	DECL_API(InternetSetOptionA);
	DECL_API(InternetQueryOptionA);
	DECL_API(HttpQueryInfoA);
	DECL_API(InternetReadFile);
	DECL_API(InternetCloseHandle);
	DECL_API(InternetQueryDataAvailable);
};

class ConnectorFSCal : public Connector
{
	// --- Profile fields (owned via func->LocalAlloc) ---
	CHAR* app_id     = NULL;
	CHAR* app_secret = NULL;

	// Runtime derived
	CHAR* access_token = NULL;
	CHAR* calendar_id  = NULL;

	// Tunable parameters
	ULONG poll_interval    = 3;
	ULONG max_event_length = 40000;
	ULONG recv_timeout     = 180;

	// --- Identity (from SetAgent) ---
	CHAR* agent_id_hex = NULL; // 8-char lower-case hex from this->agent->info->agent_id

	// --- Connection state ---
	CHAR* client_hello_id   = NULL;
	CHAR* client_channel_id = NULL;
	CHAR* server_hello_id   = NULL;
	CHAR* server_channel_id = NULL;
	ULONG read_index        = 0;

	BOOL  connected         = FALSE;

	// --- Buffers ---
	BYTE* beat_data      = NULL;
	ULONG beat_data_size = 0;
	BYTE* recv_buffer    = NULL;
	ULONG recv_size_val  = 0;

	// --- Chunk reassembly state ---
	CHAR*  chunk_msg_id      = NULL;
	ULONG  chunk_total       = 0;
	ULONG  chunk_count       = 0;
	BYTE** chunk_parts       = NULL;
	ULONG* chunk_part_sizes  = NULL;
	CHAR** chunk_event_ids   = NULL;

	FSCALFUNC* func = NULL;

	// --- Private methods ---
	BOOL RefreshToken();
	BOOL ResolveCalendar();

	BOOL CreateEvent(const CHAR* summary, const CHAR* description, const CHAR* locationName, CHAR** out_event_id);
	BOOL GetEvent(const CHAR* event_id, CHAR** out_description, CHAR** out_location_name, CHAR** out_status);
	BOOL PatchEvent(const CHAR* event_id, const CHAR* description, const CHAR* locationName);
	BOOL DeleteEvent(const CHAR* event_id);
	BOOL SearchEvents(const CHAR* query, CHAR*** out_event_ids, CHAR*** out_summaries, CHAR*** out_location_names, ULONG* out_count);

	CHAR* Base64Encode(const BYTE* data, ULONG size);
	BYTE* Base64Decode(const CHAR* encoded, ULONG* out_size);
	ULONG CountDelimiters(const CHAR* str);
	CHAR* RetrieveMessage(const CHAR* description, ULONG index);

	BOOL DoHandshake();
	BOOL CheckServerHello();
	BOOL SendData(const BYTE* data, ULONG size);
	BOOL SendDataChunked(const CHAR* encoded, ULONG encLen, const CHAR* existingDesc);
	BOOL RecvDataInternal();
	BOOL RecvAccumulatePartial();

	void ResetChunkState();

public:
	ConnectorFSCal();
	~ConnectorFSCal();

	BOOL SetProfile(void* profile, BYTE* beat, ULONG beatSize) override;
	BOOL WaitForConnection() override;
	BOOL IsConnected() override;
	void Disconnect() override;
	void Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey) override;
	BYTE* RecvData() override;
	int RecvSize() override;
	void RecvClear() override;
	void Sleep(HANDLE wakeupEvent, ULONG workingSleep, ULONG sleepDelay, ULONG jitter, BOOL hasOutput) override;
	void CloseConnector() override;
};
