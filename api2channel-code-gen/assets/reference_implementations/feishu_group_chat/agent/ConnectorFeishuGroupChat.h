#pragma once

#include <windows.h>
#include "Connector.h"
#include "TransportUtils.h"

#define FEISHU_GROUP_CHAT_DEBUG
#ifdef FEISHU_GROUP_CHAT_DEBUG
void FeishuGroupChatLogWrite(const char* level, const char* format, ...);
#define FSGC_DEBUG(format, ...) FeishuGroupChatLogWrite("DEBUG", format, ##__VA_ARGS__)
#define FSGC_INFO(format, ...)  FeishuGroupChatLogWrite("INFO", format, ##__VA_ARGS__)
#define FSGC_WARN(format, ...)  FeishuGroupChatLogWrite("WARN", format, ##__VA_ARGS__)
#define FSGC_ERROR(format, ...) FeishuGroupChatLogWrite("ERROR", format, ##__VA_ARGS__)
#else
#define FSGC_DEBUG(format, ...) ((void)0)
#define FSGC_INFO(format, ...)  ((void)0)
#define FSGC_WARN(format, ...)  ((void)0)
#define FSGC_ERROR(format, ...) ((void)0)
#endif

#if defined(LLMCC_E2E_MOCK_PORT)
#if LLMCC_E2E_MOCK_PORT < 1 || LLMCC_E2E_MOCK_PORT > 65535
#error "LLMCC_E2E_MOCK_PORT must be in 1..65535"
#endif
#endif

extern const ULONG CHUNK_RAW_SIZE;
#define MAX_CHUNKS 2048
#define MAX_LOGICAL_SIZE 215463936ULL
#define MAX_ENVELOPE_PARSE_SIZE (8UL * 1024UL * 1024UL)
#define MAX_HTTP_RESPONSE_SIZE (64UL * 1024UL * 1024UL)

typedef LPVOID HINTERNET;
typedef WORD INTERNET_PORT;
typedef HINTERNET (WINAPI *FSGC_INTERNET_OPEN_A)(LPCSTR,DWORD,LPCSTR,LPCSTR,DWORD);
typedef HINTERNET (WINAPI *FSGC_INTERNET_CONNECT_A)(HINTERNET,LPCSTR,INTERNET_PORT,LPCSTR,LPCSTR,DWORD,DWORD,DWORD_PTR);
typedef HINTERNET (WINAPI *FSGC_HTTP_OPEN_REQUEST_A)(HINTERNET,LPCSTR,LPCSTR,LPCSTR,LPCSTR,LPCSTR*,DWORD,DWORD_PTR);
typedef BOOL (WINAPI *FSGC_HTTP_SEND_REQUEST_A)(HINTERNET,LPCSTR,DWORD,LPVOID,DWORD);
typedef BOOL (WINAPI *FSGC_HTTP_QUERY_INFO_A)(HINTERNET,DWORD,LPVOID,LPDWORD,LPDWORD);
typedef BOOL (WINAPI *FSGC_INTERNET_READ_FILE)(HINTERNET,LPVOID,DWORD,LPDWORD);
typedef BOOL (WINAPI *FSGC_INTERNET_CLOSE_HANDLE)(HINTERNET);
typedef BOOL (WINAPI *FSGC_SET_FILE_POINTER_EX)(HANDLE,LARGE_INTEGER,LARGE_INTEGER*,DWORD);
typedef BOOL (WINAPI *FSGC_GET_FILE_SIZE_EX)(HANDLE,LARGE_INTEGER*);
typedef BOOL (WINAPI *FSGC_FLUSH_FILE_BUFFERS)(HANDLE);
typedef BOOL (WINAPI *FSGC_MOVE_FILE_EX_A)(LPCSTR,LPCSTR,DWORD);

struct FSGCFUNC {
	FSGC_INTERNET_OPEN_A InternetOpenA;
	FSGC_INTERNET_CONNECT_A InternetConnectA;
	FSGC_HTTP_OPEN_REQUEST_A HttpOpenRequestA;
	FSGC_HTTP_SEND_REQUEST_A HttpSendRequestA;
	FSGC_HTTP_QUERY_INFO_A HttpQueryInfoA;
	FSGC_INTERNET_READ_FILE InternetReadFile;
	FSGC_INTERNET_CLOSE_HANDLE InternetCloseHandle;
	FSGC_SET_FILE_POINTER_EX SetFilePointerEx;
	FSGC_GET_FILE_SIZE_EX GetFileSizeEx;
	FSGC_FLUSH_FILE_BUFFERS FlushFileBuffers;
	FSGC_MOVE_FILE_EX_A MoveFileExA;
};

struct FSGCEnvelope {
	CHAR* protocol;
	CHAR* listener_id;
	ULONG generation;
	CHAR* agent_id;
	CHAR* direction;
	CHAR* created_by;
	CHAR* kind;
	CHAR* msg_id;
	CHAR* correlation_id;
	CHAR* created_at;
	CHAR* expires_at;
	ULONG chunk_index;
	ULONG chunk_total;
	ULONGLONG payload_size;
	ULONG chunk_size;
	CHAR* encoding;
	CHAR* payload_sha256;
	CHAR* chunk_sha256;
	CHAR* data;
};

class ConnectorFeishuGroupChat : public Connector
{
private:
	CHAR* app_id;
	CHAR* app_secret;
	CHAR* access_token;
	ULONGLONG token_issued_ms;
	ULONGLONG token_expiry_ms;
	CHAR* listener_id;
	CHAR* tenant_key;
	CHAR* agent_id_hex;
	CHAR* chat_id;
	CHAR* hello_message_id;
	CHAR* hello_logical_id;
	CHAR* task_correlation_id;
	CHAR* message_page_token;
	CHAR* high_water_time;
	CHAR* high_water_id;
	ULONG generation;
	ULONG poll_interval_sec;
	ULONG recv_timeout_sec;
	BOOL connected;
	BOOL active_handshake;
	BYTE* beat_data;
	ULONG beat_data_size;
	BYTE* recv_buffer;
	ULONG recv_size_val;

	CHAR* chunk_msg_id;
	ULONG chunk_total;
	ULONG chunk_count;
	ULONG chunk_raw_stride;
	HANDLE chunk_temp_file;
	CHAR* chunk_temp_path;
	BYTE* chunk_seen;
	ULONG* chunk_part_sizes;
	CHAR** chunk_part_hashes;
	CHAR** chunk_object_ids;
	ULONGLONG chunk_payload_size;
	CHAR* chunk_payload_sha256;

	CHAR** pending_ack_ids;
	ULONG pending_ack_count;
	CHAR** recent_physical_ids;
	CHAR** recent_logical_ids;
	ULONG recent_physical_count;
	ULONG recent_logical_count;

	FSGCFUNC* func;

	BOOL LoadTransport();
	BOOL ParseProfile(const BYTE* data, ULONG size);
	BOOL EnsureAuthenticated();
	BOOL RefreshAccessToken(BOOL force);
	BOOL ResolveRuntimeState();
	BOOL ResolveOrCreateAgentOwnedResources();
	BOOL VerifyAgentOwnedResources();
	BOOL ListChats(CHAR*** ids, ULONG* count);
	BOOL CreateChat(CHAR** out_id);
	BOOL GetAndVerifyChat(const CHAR* id, CHAR** out_tenant);
	BOOL DoHandshake();
	BOOL WaitForServerHello();
	BOOL SendHeartbeat();
	BOOL SendResult(const BYTE* data, ULONG size);
	BOOL SendDataChunked(const BYTE* data, ULONG size, const CHAR* kind);
	BOOL SendEnvelope(const FSGCEnvelope* envelope, CHAR** out_message_id);
	BOOL PollTasks();
	BOOL ProcessListPage(TransportJsonValue* root, BOOL* has_more, CHAR** next_token);
	BOOL ProcessMessageCandidate(TransportJsonValue* item);
	BOOL DecodeTextEnvelope(const CHAR* content, FSGCEnvelope* envelope);
	BOOL ValidateInboundEnvelope(const FSGCEnvelope* envelope);
	void FreeEnvelope(FSGCEnvelope* envelope);
	BOOL AcceptTaskChunk(const FSGCEnvelope* envelope, const CHAR* physical_id);
	BOOL OpenChunkTempFile(const CHAR* msg_id);
	BOOL WriteChunkToTempFile(ULONG seq, const BYTE* data, ULONG size);
	BOOL ReadChunkTempFile(BYTE** out_data, ULONG* out_size);
	BOOL FinalizeChunkAssembly(BYTE** out_data, ULONG* out_size);
	void ResetChunkState();
	BOOL DeleteCarrier(const CHAR* message_id, BOOL known_delivered);
	BOOL CommitPendingAck();
	BOOL HttpRequest(const CHAR* method, const CHAR* official_path, const CHAR* body, BOOL include_auth,
	                 BYTE** response, ULONG* response_size, DWORD* status, BOOL retry_auth);
	BOOL LoadCheckpoint();
	BOOL SaveCheckpoint();
	BOOL SeenPhysical(const CHAR* id);
	BOOL SeenLogical(const CHAR* id);
	void RememberPhysical(const CHAR* id);
	void RememberLogical(const CHAR* id);
	void FreeOwnedState();

public:
	ConnectorFeishuGroupChat();
	~ConnectorFeishuGroupChat();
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

extern "C" Connector* CreateConnectorFeishuGroupChat();
