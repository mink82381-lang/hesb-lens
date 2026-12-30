#!/bin/bash
# Makes HESB-Lens-Setup-VERSION.exe on Linux.
#   build.sh UPDATE.zip WORKFOLDER
# UPDATE.zip is a HESB-Lens-7.x.y-update.zip (it holds the whole program). Needs: makensis, uv, unzip, curl, cairosvg + pillow, x86_64-w64-mingw32-gcc.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ZIP=$(realpath "$1"); W=$2
mkdir -p "$W/cache"; cd "$W"; rm -rf stage src; mkdir -p stage src
unzip -q "$ZIP" -d src
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/hesb_lens/__init__.py)

# Python from the Python Software Foundation (nuget.org) and the exact libraries from pypi.org, all checked by SHA-256
if [ ! -d cache/runtime ]; then
  curl -sfLo cache/python.nupkg https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg
  echo "0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8  cache/python.nupkg" | sha256sum -c --quiet
  rm -rf cache/py; unzip -q cache/python.nupkg -d cache/py
  uv pip install -q --target cache/site --python-platform x86_64-pc-windows-msvc --python-version 3.12 \
     --only-binary :all: --no-binary proxy-tools --require-hashes -r "$HERE/requirements-hashed.txt"
  uv pip install -q --target cache/vc --python-platform x86_64-pc-windows-msvc --python-version 3.12 --no-deps \
     --only-binary :all: msvc-runtime==14.51.36231
  cp -r cache/py/tools cache/runtime
  mkdir -p cache/runtime/Lib/site-packages; cp -r cache/site/. cache/runtime/Lib/site-packages/
  find cache/vc -iname '*.dll' -exec cp {} cache/runtime/ \;
  # not needed to run: headers, link libraries, pip, tests, Tk, the video reader of OpenCV,
  # and the parts of OpenVINO for graphics chips and other file formats (the text reader runs an ONNX model on the processor).
  # GitHub takes no file of 100 MB or more, so the size matters
  ( cd cache/runtime; rm -rf include libs Lib/test Lib/idlelib Lib/tkinter Lib/ensurepip Lib/turtledemo DLLs/_tkinter.pyd DLLs/tcl* DLLs/tk* tcl
    cd Lib/site-packages; rm -rf bin pip pip-* pytest _pytest pytest-* cv2/opencv_videoio_ffmpeg*.dll openvino/libs/*.lib openvino/libs/openvino_intel_npu_compiler.dll \
       openvino/libs/openvino_intel_{npu,gpu}_plugin.dll openvino/libs/cache.json openvino/libs/openvino_{tensorflow,tensorflow_lite,pytorch,gguf,paddle}_frontend.dll \
       openvino/include pygments pygments-* PIL/_avif*.pyd webview/lib/runtimes/win-{arm64,x86} webview/lib/*.aar webview/lib/*.jar; find numpy onnxruntime -type d -name tests -prune -exec rm -rf {} + )
fi
cp -r cache/runtime stage/runtime
cp -r src/hesb_lens stage/; find stage -name __pycache__ -type d -prune -exec rm -rf {} +
mkdir -p stage/samples stage/tools stage/setup
cp src/samples/{receipt.png,malay-grocery.png,electricity-bill.png,samples.zip,samples-malay.zip,electricity-2025.zip} stage/samples/
cp src/tools/faster-ai.Modelfile stage/tools/
cp "$HERE"/app/finish_setup.py stage/setup/
cp "$HERE"/app/settings.toml "$HERE"/THIRD-PARTY.txt stage/
for f in START CHECK SETUP; do sed 's/\r$//; s/$/\r/' "$HERE/app/$f.cmd" > "stage/$f.cmd"; done
sed 's/\r$//; s/$/\r/' "$HERE/app/README.md" > stage/README.md
python3 - "$W" <<'P'
import cairosvg, io, sys
from PIL import Image
w = sys.argv[1]
side = f"""<svg xmlns="http://www.w3.org/2000/svg" width="164" height="314"><defs><linearGradient id="g" x2="0.4" y2="1"><stop stop-color="#f6f5ff"/><stop offset="1" stop-color="#cfc6ff"/></linearGradient></defs><rect width="164" height="314" fill="url(#g)"/></svg>"""
mark = Image.open(io.BytesIO(cairosvg.svg2png(url=f"{w}/stage/hesb_lens/web/static/mark.svg", output_width=84))).convert("RGBA")
back = Image.open(io.BytesIO(cairosvg.svg2png(bytestring=side.encode()))).convert("RGBA")
back.alpha_composite(mark, (40, 112)); back.convert("RGB").save(f"{w}/side.bmp")
P
cp stage/hesb_lens/web/static/hesb-lens.ico stage/
# HESB Lens.exe: Python with our own name and icon, without a black window
cat > app.rc <<R
1 ICON "stage/hesb-lens.ico"
1 24 "$HERE/launcher.manifest"
1 VERSIONINFO
FILEVERSION ${VERSION//./,},0
PRODUCTVERSION ${VERSION//./,},0
BEGIN
 BLOCK "StringFileInfo"
 BEGIN
  BLOCK "040904B0"
  BEGIN
   VALUE "FileDescription", "HESB Lens"
   VALUE "ProductName", "HESB Lens"
   VALUE "FileVersion", "$VERSION"
   VALUE "ProductVersion", "$VERSION"
  END
 END
 BLOCK "VarFileInfo"
 BEGIN
  VALUE "Translation", 0x409, 1200
 END
END
R
x86_64-w64-mingw32-windres app.rc -O coff -o app.res
x86_64-w64-mingw32-gcc -O2 -Wall -s -municode -mwindows -o "stage/runtime/HESB Lens.exe" "$HERE/launcher.c" app.res
# FAST=1 packs quickly, for trying things out
if [ -n "${FAST:-}" ]; then sed "s#/SOLID lzma#zlib#; /DictSize/d" "$HERE/setup.nsi" > setup-fast.nsi; NSI=$PWD/setup-fast.nsi; else NSI=$HERE/setup.nsi; fi
makensis -V2 -DVERSION="$VERSION" -DSTAGE="$PWD/stage" -DOUT="$PWD/HESB-Lens-Setup-$VERSION.exe" "$NSI"
ls -l "HESB-Lens-Setup-$VERSION.exe"; sha256sum "HESB-Lens-Setup-$VERSION.exe"
