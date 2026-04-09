"""
py2app setup for Autofatture.app
Build with: python setup.py py2app
"""
from setuptools import setup

APP = ["run.py"]
DATA_FILES = [
    ("", ["prompt.md", ".env"]),
    ("templates", ["templates/index.html"]),
]
OPTIONS = {
    "argv_emulation": False,
    "iconfile": "Autofatture.icns",
    "plist": {
        "CFBundleName": "Autofatture",
        "CFBundleDisplayName": "Autofatture",
        "CFBundleIdentifier": "com.flixdoo.autofatture",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
    },
    "packages": [
        "flask", "jinja2", "markupsafe", "werkzeug",
        "pdfplumber", "pdfminer",
        "openai", "httpx", "httpcore", "anyio", "sniffio", "h11",
        "requests", "urllib3", "certifi", "charset_normalizer", "idna",
        "dotenv",
        "webview",
        "pydantic", "pydantic_core", "annotated_types", "typing_extensions",
        "pypdfium2",
    ],
    "includes": [
        "typing_extensions", "typing_inspect",
        "cffi", "_cffi_backend",
        "cryptography", "cryptography.hazmat", "cryptography.hazmat.bindings",
        "cryptography.hazmat.bindings._rust",
    ],
}

setup(
    app=APP,
    data_files=DATA_FILES,
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
