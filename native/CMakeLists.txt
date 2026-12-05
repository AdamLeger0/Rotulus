cmake_minimum_required(VERSION 3.20)
project(rotulus_native LANGUAGES CXX)

if(NOT WIN32)
  message(FATAL_ERROR "rotulus_native targets Windows x64 only.")
endif()

if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "Exanima and UnofficialExanimaMPMod are x64; configure a 64-bit toolchain.")
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(rotulus_native SHARED
  rotulus_xinput.cpp
  rotulus_abi.h
)

target_compile_definitions(rotulus_native PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
target_link_libraries(rotulus_native PRIVATE user32)
