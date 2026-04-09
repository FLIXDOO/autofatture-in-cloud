#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
rm -rf build dist
python setup.py py2app
echo ""
echo "Build completata: dist/Autofatture.app"
