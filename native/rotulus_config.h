#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstdint>
#include <string>

#include "rotulus_types.h"

namespace rotulus {

std::wstring ResolveConfigPath();
std::wstring ResolveLogPath();

uint16_t ParseOutputCode(const std::string& text, uint16_t fallback);
std::string FormatOutputCode(uint16_t code);

uint32_t ParseButtonMask(const std::string& text, uint32_t fallback);
std::string FormatButtonMask(uint32_t mask);

bool LoadConfigFile(const std::wstring& path, RotulusConfig& out_cfg);
bool SaveConfigFile(const std::wstring& path, const RotulusConfig& cfg);
bool EnsureDefaultConfigFile(const std::wstring& path, RotulusConfig& out_cfg);
uint64_t GetFileModifiedTick(const std::wstring& path);

}  // namespace rotulus
