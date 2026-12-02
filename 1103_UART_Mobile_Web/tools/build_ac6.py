"""Build Lab7_EnvWeb with ARM Compiler 6 directly (armclang + armlink).

The lab manual asks for route B: ARM Compiler 6 + MicroLIB.  The uVision
installation on this machine is 5.21a, and uVision only learnt to *build* with
AC6 in version 5.23: the "ARM Compiler: V6.5" dropdown exists (it comes from
TOOLS.INI) but every build is still dispatched to ARMCC 5.06.  This script
therefore drives the AC6 tools that ship in the same MDK installation, so the
same sources can be verified with the compiler the manual requires, and an
AC6-built .axf/.hex is produced next to the uVision output.

    python tools/build_ac6.py            # compile + link + hex
    python tools/build_ac6.py --clean    # drop objects first

Output goes to MDK-ARM/ac6build/ (objects, .map, .axf, .hex).
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MDK = os.path.join(ROOT, "MDK-ARM")
PROJ = os.path.join(MDK, "Lab7_EnvWeb.uvprojx")
OUT = os.path.join(MDK, "ac6build")
BIN = r"E:\M4\ARM\ARMCLANG\bin"

TARGET = "Lab7_EnvWeb"
AXF = os.path.join(OUT, TARGET + ".axf")
HEX = os.path.join(OUT, TARGET + ".hex")
MAP = os.path.join(OUT, TARGET + ".map")

# Cortex-M4F with single precision FPU, hard float - identical to the uVision
# target settings for STM32F407ZETx.
CPU = "cortex-m4"
CFLAGS = [
    "--target=arm-arm-none-eabi",
    "-mcpu=" + CPU,
    "-mfpu=fpv4-sp-d16",
    "-mfloat-abi=hard",
    "-mthumb",
    "-std=gnu11",
    "-O3",
    "-DUSE_HAL_DRIVER",
    "-DSTM32F407xx",
    "-ICore/Inc",
    "-IDrivers/STM32F4xx_HAL_Driver/Inc",
    "-IDrivers/STM32F4xx_HAL_Driver/Inc/Legacy",
    "-IDrivers/CMSIS/Device/ST/STM32F4xx/Include",
    "-IDrivers/CMSIS/Include",
]

LINK_OPTS = [
    "--cpu=Cortex-M4.fp.sp",
    "--library_type=microlib",
    "--ro-base=0x08000000",
    "--rw-base=0x20000000",
    "--entry=Reset_Handler",
    "--first=startup_stm32f407xx.o(RESET)",
    "--info=sizes",
    "--map",
]


def project_sources():
    """Every <FilePath> of the uVision project, resolved to absolute paths."""
    text = open(PROJ, encoding="utf-8").read()
    files = re.findall(r"<FilePath>(.*?)</FilePath>", text)
    out = []
    for f in files:
        p = os.path.normpath(os.path.join(MDK, f.replace("\\", "/")))
        out.append(p)
    return out


def run(cmd, cwd):
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)
    return proc.returncode, proc.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(BIN):
        sys.exit("ARM Compiler 6 not found: " + BIN)

    if args.clean and os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT, exist_ok=True)

    objs = []
    errors = []
    for src in project_sources():
        name = os.path.basename(src)
        if not os.path.isfile(src):
            errors.append("missing source: " + src)
            continue
        obj = os.path.join(OUT, os.path.splitext(name)[0] + ".o")
        if name.endswith(".s"):
            # startup file is armasm syntax -> legacy assembler of AC6.
            # __MICROLIB makes it export __initial_sp and define
            # __use_two_region_memory instead of importing them from the
            # standard C library (required because we link with MicroLIB).
            cmd = [os.path.join(BIN, "armasm.exe"),
                   "--cpu=Cortex-M4.fp.sp",
                   "--pd", "__MICROLIB SETA 1",
                   "-o", obj, src]
        else:
            cmd = ([os.path.join(BIN, "armclang.exe")] + CFLAGS +
                   ["-c", "-o", obj, src])
        rc, log = run(cmd, ROOT)
        print("[%s] %s" % ("ok" if rc == 0 else "!!", name))
        if rc != 0:
            errors.append(name + "\n" + log)
            continue
        objs.append(obj)

    if errors:
        print("\n=== compile errors ===")
        for e in errors:
            print(e)
        sys.exit(1)

    rc, log = run([os.path.join(BIN, "armlink.exe")] + LINK_OPTS +
                  ["--output=" + AXF, "--list=" + MAP] + objs, OUT)
    print("--- armlink ---")
    print(log.strip())
    if rc != 0:
        sys.exit(1)

    rc, log = run([os.path.join(BIN, "fromelf.exe"),
                   "--i32combined", "--output=" + HEX, AXF], OUT)
    if rc != 0:
        print(log)
        sys.exit(1)

    print("--- output ---")
    # armlink writes its size summary into the map file
    if os.path.isfile(MAP):
        for line in open(MAP, encoding="utf-8", errors="replace"):
            if line.strip().startswith("Total "):
                print(line.rstrip())
    for f in (AXF, HEX):
        print("%s  %d bytes" % (f, os.path.getsize(f)))


if __name__ == "__main__":
    main()
