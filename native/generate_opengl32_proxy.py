"""Generate MASM x64 jump stubs, export name table, and .def from System32\\opengl32.dll."""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path


def parse_pe_exports(dll_path: Path) -> list[tuple[int, str]]:
    data = dll_path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise RuntimeError(f"Not a valid PE file: {dll_path}")

    num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic != 0x20B:
        raise RuntimeError(f"Expected PE32+ x64 DLL at {dll_path}, got magic {magic:#x}")

    exp_rva, _exp_size = struct.unpack_from("<II", data, opt_off + 112)
    sec_off = opt_off + opt_size
    sections = [struct.unpack_from("<IIII", data, sec_off + i * 40 + 8) for i in range(num_sec)]

    def rva_to_off(rva: int) -> int:
        for vsize, vrva, rsize, rptr in sections:
            span = max(vsize, rsize)
            if vrva <= rva < vrva + span:
                return rptr + (rva - vrva)
        raise RuntimeError(f"RVA {rva:#x} not found in any section")

    exp_off = rva_to_off(exp_rva)
    ord_base, _num_funcs, num_names, _funcs_rva, names_rva, ords_rva = struct.unpack_from(
        "<IIIIII", data, exp_off + 16
    )
    names_off = rva_to_off(names_rva)
    ords_off = rva_to_off(ords_rva)

    exports: list[tuple[int, str]] = []
    for i in range(num_names):
        name_rva = struct.unpack_from("<I", data, names_off + i * 4)[0]
        ord_idx = struct.unpack_from("<H", data, ords_off + i * 2)[0]
        noff = rva_to_off(name_rva)
        end = data.index(b"\x00", noff)
        name = data[noff:end].decode("ascii")
        exports.append((ord_base + ord_idx, name))

    exports.sort(key=lambda item: item[0])
    return exports


def generate(out_dir: Path, system_opengl: Path | None = None) -> int:
    if system_opengl is None:
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        system_opengl = Path(sys_root) / "System32" / "opengl32.dll"

    exports = parse_pe_exports(system_opengl)
    out_dir.mkdir(parents=True, exist_ok=True)

    wgl_swap_idx = next((idx for idx, (_ord, name) in enumerate(exports) if name == "wglSwapBuffers"), None)
    if wgl_swap_idx is None:
        raise RuntimeError(f"Could not find wglSwapBuffers export in {system_opengl}")

    # 1. C++ header include with export names
    inc_lines = [
        "// Auto-generated from System32\\opengl32.dll. Do not edit manually.",
        f"static constexpr size_t kOpenGLExportCount = {len(exports)};",
        f"static constexpr size_t kWglSwapBuffersIndex = {wgl_swap_idx};",
        "static constexpr const char* kOpenGLExportNames[kOpenGLExportCount] = {",
    ]
    for _ord_num, name in exports:
        inc_lines.append(f'    "{name}",')
    inc_lines.append("};")
    (out_dir / "opengl32_names.inc").write_text("\n".join(inc_lines) + "\n", encoding="utf-8")

    # 2. Module definition (.def)
    max_ord = max(ord_num for ord_num, _ in exports)
    def_lines = [
        "LIBRARY opengl32",
        "EXPORTS",
    ]
    for idx, (ord_num, name) in enumerate(exports):
        if name == "wglSwapBuffers":
            def_lines.append(f"    {name}=rotulus_wglSwapBuffers @{ord_num}")
        else:
            def_lines.append(f"    {name}=rotulus_gl_stub_{idx} @{ord_num}")
    def_lines.append(f"    RotulusProxyInfo @{max_ord + 1}")
    (out_dir / "opengl32.def").write_text("\n".join(def_lines) + "\n", encoding="utf-8")

    # 3. MASM x64 export stubs + cold-path dispatcher
    asm_lines = [
        "; Auto-generated MASM x64 forwarding stubs for opengl32.dll",
        "EXTERN g_orig_gl_procs:QWORD",
        "EXTERN rotulus_proxy_ensure_loaded:PROC",
        "",
        ".code",
        "",
        "rotulus_gl_cold_dispatch PROC",
        "    sub rsp, 152",
        "    mov qword ptr [rsp + 32], rcx",
        "    mov qword ptr [rsp + 40], rdx",
        "    mov qword ptr [rsp + 48], r8",
        "    mov qword ptr [rsp + 56], r9",
        "    mov qword ptr [rsp + 64], r10",
        "    mov qword ptr [rsp + 72], r11",
        "    movdqa xmmword ptr [rsp + 80], xmm0",
        "    movdqa xmmword ptr [rsp + 96], xmm1",
        "    movdqa xmmword ptr [rsp + 112], xmm2",
        "    movdqa xmmword ptr [rsp + 128], xmm3",
        "    call rotulus_proxy_ensure_loaded",
        "    movdqa xmm0, xmmword ptr [rsp + 80]",
        "    movdqa xmm1, xmmword ptr [rsp + 96]",
        "    movdqa xmm2, xmmword ptr [rsp + 112]",
        "    movdqa xmm3, xmmword ptr [rsp + 128]",
        "    mov rcx, qword ptr [rsp + 32]",
        "    mov rdx, qword ptr [rsp + 40]",
        "    mov r8,  qword ptr [rsp + 48]",
        "    mov r9,  qword ptr [rsp + 56]",
        "    mov r10, qword ptr [rsp + 64]",
        "    mov r11, qword ptr [rsp + 72]",
        "    add rsp, 152",
        "    lea r11, g_orig_gl_procs",
        "    mov rax, qword ptr [r11 + r10*8]",
        "    test rax, rax",
        "    jz short rotulus_gl_null_ret",
        "    jmp rax",
        "rotulus_gl_null_ret:",
        "    xor eax, eax",
        "    ret",
        "rotulus_gl_cold_dispatch ENDP",
        "",
    ]

    for idx in range(len(exports)):
        asm_lines.extend(
            [
                f"rotulus_gl_stub_{idx} PROC",
                f"    mov rax, qword ptr [g_orig_gl_procs + {idx * 8}]",
                "    test rax, rax",
                f"    jz short cold_{idx}",
                "    jmp rax",
                f"cold_{idx}:",
                f"    mov r10d, {idx}",
                "    jmp rotulus_gl_cold_dispatch",
                f"rotulus_gl_stub_{idx} ENDP",
                "",
            ]
        )

    asm_lines.append("END")
    (out_dir / "opengl32_exports.asm").write_text("\n".join(asm_lines) + "\n", encoding="utf-8")
    return len(exports)


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "generated"
    count = generate(out_dir)
    print(f"Generated opengl32.dll proxy artifacts ({count} exports) in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
