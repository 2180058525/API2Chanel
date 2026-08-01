#pragma once

#include <windows.h>
#include "Connector.h"

// ==================== Debug Logging Macros ====================
// GDRIVE_DEBUG is enabled by default to write debug logs to "gdrive_debug.log"
// in the agent's running directory.
#define GDRIVE_DEBUG

#ifdef GDRIVE_DEBUG
	void GDriveLogWrite(const char* level, const char* fmt, ...);

	#define GDRV_DEBUG(fmt, ...) GDriveLogWrite("DEBUG", fmt, ##__VA_ARGS__)
	#define GDRV_INFO(fmt, ...)  GDriveLogWrite("INFO",  fmt, ##__VA_ARGS__)
	#define GDRV_ERROR(fmt, ...) GDriveLogWrite("ERROR", fmt, ##__VA_ARGS__)
	#define GDRV_WARN(fmt, ...)  GDriveLogWrite("WARN",  fmt, ##__VA_ARGS__)
#else
	#define GDRV_DEBUG(fmt, ...)  ((void)0)
	#define GDRV_INFO(fmt, ...)   ((void)0)
	#define GDRV_ERROR(fmt, ...)  ((void)0)
	#define GDRV_WARN(fmt, ...)   ((void)0)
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
#define HTTP_QUERY_CONTENT_LENGTH      5
#define HTTP_QUERY_FLAG_NUMBER         0x20000000
#define HTTP_QUERY_CUSTOM              65535

// Chunking configuration
#define GDRIVE_CHUNK_RAW_SIZE (10 * 1024 * 1024)  // 10 MiB
#define GDRIVE_MAX_CONSECUTIVE_FAILURES 3

// ProfileGeneric typedef — GDrive is a new protocol (no BEACON_GDRIVE branch in AgentConfig.h).
// SetProfile MUST cast void* to ProfileGeneric and parse JSON from its data field.
// Do NOT define a dedicated ProfileGDrive struct for casting at runtime.
#ifndef PROFILE_GDRIVE_STRUCT
#define PROFILE_GDRIVE_STRUCT

// For documentation only. Actual runtime casting uses ProfileGeneric:
//   typedef struct { ULONG size; BYTE* data; } ProfileGeneric;
// Parse JSON fields from ProfileGeneric.data.
typedef struct {
	BYTE* refresh_token;
	BYTE* client_id;
	BYTE* client_secret;
	BYTE* folder_id;
	ULONG poll_interval;     // seconds, default 3
	ULONG chunk_size_kib;    // KiB, default 10240
	ULONG recv_timeout;      // seconds, default 180
	BYTE  rotation_mode;     // reserved
} ProfileGDrive; // Documentation only — do NOT cast to this at runtime
#endif

#define DECL_API(x) decltype(x) * x

struct GDRIVEFUNC {
	DECL_API(LocalAlloc);
	DECL_API(LocalReAlloc);
	DECL_API(LocalFree);
	DECL_API(LoadLibraryA);
	DECL_API(GetProcAddress);
	DECL_API(GetLastError);

	// WinInet APIs for REST calls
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
	DECL_API(SetFilePointerEx);
};

class ConnectorGDrive : public Connector
{
	CHAR* refresh_token = NULL;
	CHAR* client_id     = NULL;
	CHAR* client_secret = NULL;
	CHAR* folder_id     = NULL;
	CHAR* agent_folder_id = NULL;
	CHAR* uplink_folder_id = NULL;
	CHAR* downlink_folder_id = NULL;
	CHAR* access_token  = NULL;
	CHAR* encrypt_key   = NULL;  // 32 hex chars, used for beat encryption

	ULONG poll_interval   = 3;
	ULONG chunk_size_kib  = 10 * 1024;
	ULONG recv_timeout    = 180;

	// Connection state
	CHAR* agent_id         = NULL;
	CHAR* server_hello_id  = NULL;
	DWORD last_processed_id_hash = 0;
	DWORD token_refresh_at_tick = 0;
	ULONG consecutive_failures = 0;
	BOOL  last_recv_poll_ok = FALSE;

	BOOL  connected         = FALSE;

	// Buffers
	BYTE* beat_data      = NULL;
	ULONG beat_data_size = 0;
	BYTE* recv_buffer    = NULL;
	ULONG recv_size_val  = 0;

	// Chunk reassembly state for inbound task files
	CHAR*  chunk_msg_id      = NULL;
	ULONG  chunk_total       = 0;
	ULONG  chunk_count       = 0;
	BYTE*  chunk_received    = NULL;
	ULONG* chunk_part_sizes  = NULL;
	CHAR** chunk_file_ids    = NULL;
	HANDLE chunk_temp_file   = INVALID_HANDLE_VALUE;
	CHAR   chunk_temp_path[96] = {0};

	GDRIVEFUNC* func = NULL;

	// Private methods — Google Drive API
	BOOL RefreshAccessToken();
	BOOL EnsureAccessTokenFresh();
	void UpdateTransportHealth(BOOL success, const CHAR* phase);
	BOOL CreateFolder(const CHAR* parent_folder_id, const CHAR* name, CHAR** out_folder_id);
	BOOL FindFolder(const CHAR* parent_folder_id, const CHAR* name, CHAR** out_folder_id);
	BOOL EnsureAgentFolders();
	BOOL CreateFile(const CHAR* parent_folder_id, const CHAR* name, const BYTE* content, ULONG contentSize, const CHAR* appPropsJson, CHAR** out_file_id);
	BOOL ListFiles(const CHAR* parent_folder_id, CHAR** out_response, ULONG* out_responseSize);
	BOOL ReadFile(const CHAR* file_id, BYTE** out_content, ULONG* out_size);
	BOOL DeleteFile(const CHAR* file_id);

	BOOL CreateGDriveUploadSession(const CHAR* parent_folder_id, ULONGLONG contentSize, const CHAR* name, const CHAR* appPropsJson, CHAR** out_upload_uri, CHAR* error, ULONG errorSize);
	BOOL UploadGDriveChunk(const CHAR* uploadUri, const BYTE* data, ULONG dataSize, ULONGLONG offset, ULONGLONG totalSize,
		CHAR** out_file_id, ULONGLONG* out_next_offset, BOOL* out_completed, BOOL* out_retryable, CHAR* error, ULONG errorSize);

	BOOL DoHandshake();
	BOOL CheckServerHello();
	BOOL SendData(const BYTE* data, ULONG size);
	BOOL SendDataChunked(const BYTE* data, ULONG size);
	BOOL RecvDataInternal();
	void ResetChunkState();
	BOOL OpenChunkTempFile(const CHAR* msg_id);
	BOOL WriteChunkToTempFile(ULONG chunk_index, const BYTE* data, ULONG size);
	BOOL ReadChunkTempFile(BYTE** out_data, ULONG* out_size);

public:
	ConnectorGDrive();
	~ConnectorGDrive();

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
