#pragma once
#include <cJSON.h>
#include <string_view>
class McpServer;
namespace music {
void Register(McpServer&);
bool Valid(std::string_view name, const cJSON* args);
}  // namespace music
