#pragma once

#include <stdint.h>

#ifdef _WIN32
#  ifdef ROTULUS_NATIVE_EXPORTS
#    define ROTULUS_API __declspec(dllexport)
#  else
#    define ROTULUS_API __declspec(dllimport)
#  endif
#else
#  define ROTULUS_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Tagged onto every synthetic SendInput event so external input probes can
 * distinguish Rotulus output from Steam Input / physical keyboard/mouse. */
#define ROTULUS_EXTRA_INFO ((uintptr_t)0x524F5455u)

typedef struct RotulusGamepadState {
    uint8_t connected;
    uint8_t reserved[3];
    uint32_t packet_number;
    uint16_t buttons;
    uint8_t left_trigger;
    uint8_t right_trigger;
    int16_t thumb_lx;
    int16_t thumb_ly;
    int16_t thumb_rx;
    int16_t thumb_ry;
} RotulusGamepadState;

/* Initialize dynamic XInput DLL lookup (1_4 -> 1_3 -> 9_1_0). Returns 1 on success. */
ROTULUS_API int rotulus_xinput_init(void);

/* Poll controller index [0..3]. Returns 1 if connected, 0 if disconnected, -1 if uninitialized. */
ROTULUS_API int rotulus_xinput_poll(uint32_t controller_index, RotulusGamepadState* out_state);

/* Query Win32 GetLastInputInfo tick count (ms) for external-input conflict correlation. */
ROTULUS_API int rotulus_detect_external_input(uint32_t* out_last_input_ms);

/* Release loaded XInput module handle. */
ROTULUS_API void rotulus_shutdown(void);

#ifdef __cplusplus
}
#endif
