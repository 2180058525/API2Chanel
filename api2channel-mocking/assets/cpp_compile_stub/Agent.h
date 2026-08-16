#pragma once
#include <windows.h>

struct AgentInfo {
    DWORD agent_id = 0;
};

struct AgentConfig {
    ULONG listener_type = 0;
};

class Agent {
public:
    AgentInfo* info = nullptr;
    AgentConfig* config = nullptr;
};
