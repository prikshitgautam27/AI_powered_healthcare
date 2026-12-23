"""Docker build step: download PDF_URL, build the index, delete the PDF."""
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

url = os.environ.get("PDF_URL", "").strip()
if not url:
    print("PDF_URL not set: building without an index (mount one at /app/vectorstore).")
    sys.exit(0)

with tempfile.TemporaryDirectory() as tmp:
    pdf = Path(tmp) / "Gale Encyclopedia of Medicine.pdf"
    request = urllib.request.Request(url, headers={"User-Agent": "mediquery-build"})
    with urllib.request.urlopen(request, timeout=120) as response:
        pdf.write_bytes(response.read())
    if not pdf.read_bytes()[:5] == b"%PDF-":
        sys.exit("PDF_URL did not return a PDF. Use a direct download link, not a preview page.")
    subprocess.run([sys.executable, "-m", "scripts.ingest", "--data-dir", tmp], check=True)
