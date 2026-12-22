#!/usr/bin/env bash
set -eu

cd "$(dirname "$0")"

PYTHON=${PYTHON:-/usr/bin/python3}

"$PYTHON" -m pip --version >/dev/null || {
    echo 'Build requires python3-pip.'
    exit 1
}

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

mkdir -p "$stage/pythonpath" "$stage/META-INF" dist

# Install bundled dependencies
"$PYTHON" -m pip install \
    --disable-pip-version-check \
    --only-binary=:all: \
    --target "$stage/pythonpath" \
    -r requirements.txt

# Apply citeproc compatibility patch
"$PYTHON" patch_citeproc.py "$stage/pythonpath"

# Copy application files
cp csl_manager.py cloud_api.py cloud_sync.py publisher.py publisher_ui.py "$stage/pythonpath/"

cp handler.py \
    handler.components \
    description.xml \
    Addons.xcu \
    Accelerators.xcu \
    ProtocolHandler.xcu \
    README.md \
    LICENSE \
    icon.png \
    requirements.txt \
    "$stage/"


cp META-INF/manifest.xml "$stage/META-INF/"

# Validate bundled engine
PYTHONPATH="$stage/pythonpath" "$PYTHON" -c '
import citeproc
from lxml import etree
import csl_manager
csl_manager.processor()
print("Engine imports OK")
'

# Run regression tests
PYTHONPATH="$stage/pythonpath" \
    "$PYTHON" -m unittest -v test_csl.py test_cloud.py test_publisher.py

# Package extension
out="$PWD/dist/citekit-libreoffice-1.0.0.oxt"

rm -f "$out"

(cd "$stage" && zip -qr "$out" . \
    -x '*/__pycache__/*' '*.pyc')

unzip -tq "$out"

printf '%s\n' "$out"
