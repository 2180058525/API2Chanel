#pragma once

#include <windows.h>
#include "Connector.h"

#define FEISHU_CHAT_DEBUG
#ifdef FEISHU_CHAT_DEBUG
void FeishuChatLogWrite(const char* level, const char* fmt, ...);
#define FCHAT_DEBUG(fmt, ...) FeishuChatLogWrite("DEBUG", fmt, ##__VA_ARGS__)
#define FCHAT_INFO(fmt, ...)  FeishuChatLogWrite("INFO", fmt, ##__VA_ARGS__)
#define FCHAT_WARN(fmt, ...)  FeishuChatLogWrite("WARN", fmt, ##__VA_ARGS__)
#define FCHAT_ERROR(fmt, ...) FeishuChatLogWrite("ERROR", fmt, ##__VA_ARGS__)
#else
#define FCHAT_DEBUG(fmt, ...) ((void)0)
#define FCHAT_INFO(fmt, ...)  ((void)0)
#define FCHAT_WARN(fmt, ...)  ((void)0)
#define FCHAT_ERROR(fmt, ...) ((void)0)
#endif

typedef LPVOID HINTERNET;
typedef WORD INTERNET_PORT;
WINBASEAPI HINTERNET WINAPI InternetOpenA(LPCSTR,DWORD,LPCSTR,LPCSTR,DWORD);
WINBASEAPI HINTERNET WINAPI InternetConnectA(HINTERNET,LPCSTR,INTERNET_PORT,LPCSTR,LPCSTR,DWORD,DWORD,DWORD_PTR);
WINBASEAPI HINTERNET WINAPI HttpOpenRequestA(HINTERNET,LPCSTR,LPCSTR,LPCSTR,LPCSTR,LPCSTR*,DWORD,DWORD_PTR);
WINBASEAPI BOOL WINAPI HttpSendRequestA(HINTERNET,LPCSTR,DWORD,LPVOID,DWORD);
WINBASEAPI BOOL WINAPI HttpQueryInfoA(HINTERNET,DWORD,LPVOID,LPDWORD,LPDWORD);
WINBASEAPI BOOL WINAPI InternetReadFile(HINTERNET,LPVOID,DWORD,LPDWORD);
WINBASEAPI BOOL WINAPI InternetCloseHandle(HINTERNET);

#define INTERNET_OPEN_TYPE_PRECONFIG 0
#define INTERNET_SERVICE_HTTP 3
#define INTERNET_FLAG_RELOAD 0x80000000
#define INTERNET_FLAG_NO_CACHE_WRITE 0x04000000
#define INTERNET_FLAG_NO_COOKIES 0x00080000
#define INTERNET_FLAG_SECURE 0x00800000
#define HTTP_QUERY_STATUS_CODE 19
#define HTTP_QUERY_FLAG_NUMBER 0x20000000

#define FEISHU_CHAT_RAW_CHUNK 24576
#define FEISHU_CHAT_MAX_CHUNKS 2048

#define DECL_API(x) decltype(x) * x
typedef BOOL (WINAPI *FEISHU_READ_FILE)(HANDLE,LPVOID,DWORD,LPDWORD,LPVOID);
struct FEISHUCHATFUNC {
    DECL_API(LocalAlloc); DECL_API(LocalReAlloc); DECL_API(LocalFree);
    DECL_API(LoadLibraryA); DECL_API(GetProcAddress); DECL_API(GetLastError);
    FEISHU_READ_FILE ReadFile;
    DECL_API(InternetOpenA); DECL_API(InternetConnectA); DECL_API(HttpOpenRequestA);
    DECL_API(HttpSendRequestA); DECL_API(HttpQueryInfoA); DECL_API(InternetReadFile); DECL_API(InternetCloseHandle);
};

class ConnectorFeishuChat : public Connector
{
private:
    CHAR* app_id = NULL;
    CHAR* app_secret = NULL;
    CHAR* access_token = NULL;
    ULONGLONG token_expiry_ms = 0;
    CHAR* agent_id_hex = NULL;
    CHAR* tenant_key = NULL;
    CHAR* chat_id = NULL;
    CHAR* hello_message_id = NULL;
    CHAR* thread_id = NULL;
    CHAR* chat_page_token = NULL;
    CHAR* thread_page_token = NULL;
    CHAR* thread_high_water_time = NULL;
    CHAR* thread_high_water_id = NULL;
    ULONG generation = 0;
    ULONG poll_interval = 5;
    ULONG recv_timeout = 600;
    BOOL connected = FALSE;
    BYTE* beat_data = NULL;
    ULONG beat_data_size = 0;
    BYTE* recv_buffer = NULL;
    ULONG recv_size_val = 0;

    CHAR* chunk_msg_id = NULL;
    CHAR* chunk_sha256 = NULL;
    ULONG chunk_total = 0;
    ULONG chunk_count = 0;
    ULONG chunk_encoded_size = 0;
    BYTE** chunk_parts = NULL;
    ULONG* chunk_part_sizes = NULL;
    CHAR** chunk_message_ids = NULL;

    CHAR** recent_physical_ids = NULL;
    CHAR** recent_logical_ids = NULL;
    ULONG recent_physical_count = 0;
    ULONG recent_logical_count = 0;

    FEISHUCHATFUNC* func = NULL;

    BOOL RefreshAccessToken(BOOL force);
    BOOL ResolveOrCreateChat();
    BOOL ValidateChat(const CHAR* id, const CHAR* expectedMarker, CHAR** outTenant);
    BOOL CreateChat(const CHAR* marker, ULONG generation, CHAR** outChatID, CHAR** outTenant);
    BOOL DoHandshake();
    BOOL WaitForServerHello();
    BOOL SendUplink(const BYTE* data, ULONG size, const CHAR* kind);
    BOOL PollTasks();
    BOOL ConsumeTaskChunk(const CHAR* msgID, const CHAR* sha256, const CHAR* data,
                          const CHAR* messageID, ULONG chunkIndex, ULONG chunkTotal,
                          ULONG encodedSize);
    BOOL DeleteMessage(const CHAR* messageID, BOOL knownDelivered);
    BOOL HttpJson(const CHAR* method, const CHAR* path, const CHAR* body, BYTE** response, ULONG* responseSize, DWORD* status, BOOL retryAuth);
    void ResetChunkState();
    void ResetCarrierState();
    BOOL SeenPhysical(const CHAR* id);
    BOOL SeenLogical(const CHAR* id);
    void RememberPhysical(const CHAR* id);
    void RememberLogical(const CHAR* id);
    void SaveCheckpoint();
    void LoadCheckpoint();

public:
    ConnectorFeishuChat();
    ~ConnectorFeishuChat();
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
