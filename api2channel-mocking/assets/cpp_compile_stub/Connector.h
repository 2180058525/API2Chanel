#pragma once
#include <windows.h>
#include "Agent.h"

class Connector
{
protected:
    Agent* agent = nullptr;

public:
    virtual ~Connector() {}
    virtual void SetAgent(Agent* agentPtr) { this->agent = agentPtr; }
    virtual BOOL SetProfile(void* profile, BYTE* beat, ULONG beatSize) = 0;
    virtual BOOL WaitForConnection() = 0;
    virtual BOOL IsConnected() = 0;
    virtual void Disconnect() = 0;
    virtual void Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey) = 0;
    virtual BYTE* RecvData() = 0;
    virtual int RecvSize() = 0;
    virtual void RecvClear() = 0;
    virtual void Sleep(HANDLE wakeupEvent, ULONG workingSleep, ULONG sleepDelay, ULONG jitter, BOOL hasOutput) = 0;
    virtual void CloseConnector() = 0;
};
