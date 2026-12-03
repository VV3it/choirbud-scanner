#!/usr/bin/env bash
# Installs the pinned homr (model 566) in its own environment under $HOME/homr. Used by the GitHub Actions workflow on a cache miss.
# Same steps as the README. homr and its models are AGPL-3.0.
set -euo pipefail
COMMIT=412ec80a2f08d42f42416e84b6bbd213055c74df
ROOT="$HOME/homr"
mkdir -p "$ROOT"
curl -fsSL "https://github.com/liebharc/homr/archive/${COMMIT}.zip" -o "$ROOT/homr.zip"
unzip -q "$ROOT/homr.zip" -d "$ROOT/src"
rm "$ROOT/homr.zip"
python -m venv "$ROOT/venv"
"$ROOT/venv/bin/python" -m pip install --quiet "numpy>=2.4.2,<3" "opencv-python-headless>=4.13.0.92,<6" "Pillow>=12.1.1,<14" \
  "typing_extensions>=4.15.0,<5" "rapidocr>=3.7.0,<4" "requests>=2.32.5,<3" "pypdfium2>=4,<6" "onnxruntime>=1.24.1,<2"
cd "$ROOT/src/homr-${COMMIT}"
PYTHONPATH="$(pwd)" "$ROOT/venv/bin/python" -c "import sys; sys.argv=['homr','--init','--no-title']; from homr.main import main; main()"
echo "homr ready in $ROOT"
