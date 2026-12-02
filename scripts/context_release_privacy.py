"""Review exact new Git objects, including the nested paper archive; never print matched values."""
import io
import re
import subprocess
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
ARCHIVE="0f87278ba3921be73ff7b3536996a6788a152322"
DENIED={".env",".venv",".appworld",".upstream","node_modules","broker_turns","turns","__pycache__"}
PATTERNS={
    "credential":rb"(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{12,})",
    "home path":rb"/(?:Users|home)/[^/\s]+/",
    "simulation address":rb"\b[\w.+-]+@(?:gmail\.com|yahoo\.com|outlook\.com|hotmail\.com|[a-z]+\.local)\b",
}
# Translate patterns here at runtime so the scanner can audit its own source.
def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)

def validate_name(name):
    path=PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or DENIED.intersection(path.parts) or name.startswith("artifacts/") or path.suffix in {".sqlite",".db",".log",".pid",".jsonl",".bundle"}:
        raise ValueError(f"Private or unexpected release path: {name}")

def check_blob(name,data):
    validate_name(name)
    if name.endswith(".zip"):
        with ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                if PurePosixPath(member).suffix not in {".tex",".bib",".cls",".bst",".pdf",".png",".md"}: raise ValueError("Unexpected manuscript member type")
                check_blob(member,z.read(member))
        return
    if name.endswith(".pdf"):
        with TemporaryDirectory() as tmp:
            pdf=Path(tmp)/"review.pdf"
            pdf.write_bytes(data)
            data=subprocess.check_output(["pdftotext",str(pdf),"-"])+subprocess.check_output(["pdfinfo",str(pdf)])
    for label,p in PATTERNS.items():
        if re.search(p,data,re.I):
            raise ValueError(f"{label} needs review in {name}")
    if SECRET and SECRET in data:
        raise ValueError(f"Secret present in {name}")

def main():
    global SECRET
    from src.upstream_budget import shared_files, credential
    SECRET=credential(shared_files()[1]).encode()
    names=git("diff","--cached","--name-only","--diff-filter=ACMR",ARCHIVE).decode().splitlines()
    for name in names: check_blob(name,git("show",":"+name))
    print(f"{len(names)} staged research paths and archive contents checked")

SECRET=b""
if __name__=="__main__":
    main()
