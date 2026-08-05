#pragma once
#include <windows.h>

struct AgentInfo {
    DWORD agent_id = 0;
};

class Agent {
public:
    AgentInfo* info = nullptr;
};
