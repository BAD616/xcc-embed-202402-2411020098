"""Patch the CubeMX generated MDK-ARM project for the assignment tool chain.

CubeMX writes an ARMCC (AC5) project because the "MDK-ARM V5.32" tool chain was
selected while generating code.  The lab manual asks for route B:

  * ARM Compiler 6
  * Use MicroLIB
  * Create HEX file
  * the four hand written application modules must be part of the build

Everything else (include paths, defines, start-up file, scatter/linker settings)
is already correct in the generated project, so the script only touches these
few elements and is safe to run again after regenerating the code.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PROJ = os.path.join(ROOT, "MDK-ARM", "Lab7_EnvWeb.uvprojx")

# compiled by the project but not created by CubeMX
USER_FILES = ["app.c", "lcd.c", "seg.c", "dht11.c"]
USER_GROUP = "Application/User/Core"

PCCUSED = "<pCCUsed>6050000::V6.5::ARMCLANG</pCCUsed>"
FILE_BLOCK = """            <File>
              <FileName>{name}</FileName>
              <FileType>1</FileType>
              <FilePath>../Core/Src/{name}</FilePath>
            </File>
"""


def set_value(text, tag, value):
    """Replace the content of the first <tag>...</tag> pair."""
    pattern = re.compile(r"<%s>.*?</%s>" % (tag, tag), re.S)
    new = "<%s>%s</%s>" % (tag, value, tag)
    if not pattern.search(text):
        return text, False
    return pattern.sub(lambda m: new, text, count=1), True


def main():
    with open(PROJ, "r", encoding="utf-8") as f:
        text = f.read()

    # 1. ARM Compiler 6 ------------------------------------------------------
    # Keep exactly one <pCCUsed> element: CubeMX may already have written an
    # ARMCC one, and a second one confuses uVision.
    if "<pCCUsed>" in text:
        text = re.sub(r"<pCCUsed>.*?</pCCUsed>", PCCUSED, text, count=1)
    else:
        text = text.replace(
            "      <ToolsetName>ARM-ADS</ToolsetName>\n",
            "      <ToolsetName>ARM-ADS</ToolsetName>\n" + PCCUSED + "\n",
            1,
        )

    if "<uAC6>" not in text:
        text = text.replace(
            "      <ToolsetName>ARM-ADS</ToolsetName>\n",
            "      <ToolsetName>ARM-ADS</ToolsetName>\n      <uAC6>1</uAC6>\n",
            1,
        )
    else:
        text = re.sub(r"<uAC6>.*?</uAC6>", "<uAC6>1</uAC6>", text, count=1)

    # 2. MicroLIB and HEX output --------------------------------------------
    text, ok = set_value(text, "useUlib", "1")
    if not ok:
        sys.exit("useUlib not found")
    text, ok = set_value(text, "CreateHexFile", "1")
    if not ok:
        sys.exit("CreateHexFile not found")

    # 3. add the hand written modules to the CubeMX file group ---------------
    missing = [n for n in USER_FILES
               if "<FileName>%s</FileName>" % n not in text]
    if missing:
        group_start = text.index("<GroupName>%s</GroupName>" % USER_GROUP)
        files_open = text.index("<Files>", group_start) + len("<Files>")
        files_close = text.index("</Files>", files_open)
        block = "".join(FILE_BLOCK.format(name=n) for n in missing)
        text = text[:files_close] + block + text[files_close:]

    with open(PROJ, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    print("patched", PROJ)
    print("added  :", ", ".join(missing) if missing else "(nothing, already present)")
    print("AC6    :", "<uAC6>1</uAC6>" in text)
    print("uLib   :", "<useUlib>1</useUlib>" in text)
    print("hex    :", "<CreateHexFile>1</CreateHexFile>" in text)


if __name__ == "__main__":
    main()
