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
SRC="$ROOT/src/homr-${COMMIT}"

# The model-566 files are no longer published by homr (its release page dropped them: a download now answers 404), so this
# repository keeps its own copy as a release asset. The checksum makes sure the file is the one that was measured.
MODELS_URL="https://github.com/VV3it/choirbud-scanner/releases/download/models-566/homr-models-566.zip"
MODELS_SHA256="e6d49e976705c38765e62e9bb29592b8bdce7414682a05698e43ee94c1c7d7f7"
curl -fsSL --retry 5 --retry-delay 5 "$MODELS_URL" -o "$ROOT/models.zip"
echo "${MODELS_SHA256}  $ROOT/models.zip" | sha256sum -c -
unzip -q -o "$ROOT/models.zip" -d "$SRC"
rm "$ROOT/models.zip"

# homr's own start-up check: finds the model files already in place, so it downloads nothing
cd "$SRC"
PYTHONPATH="$(pwd)" "$ROOT/venv/bin/python" -c "import sys; sys.argv=['homr','--init','--no-title']; from homr.main import main; main()"
echo "homr ready in $ROOT"
