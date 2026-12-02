"""Build and verify an Overleaf-ready report from the branch's English Markdown."""
import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/UPSTREAM_BASELINE_REPORT.md"
OUTPUT = ROOT / "deliverables/upstream_baseline"
REMOTE = "https://github.com/Lmy0415/dase7506-agent-harness-clean/blob/research/upstream-harness-baseline/"
PREAMBLE = r"""\documentclass[11pt,a4paper]{article}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[margin=25mm,top=22mm,bottom=24mm]{geometry}
\usepackage{array,booktabs,longtable,calc}
\usepackage{xcolor}
\usepackage{hyperref}
\definecolor{linktone}{HTML}{24566F}
\hypersetup{colorlinks=true,linkcolor=linktone,urlcolor=linktone,pdfauthor={},pdftitle={TITLE}}
\setcounter{secnumdepth}{0}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0.55em plus 0.1em minus 0.1em}
\setlength{\tabcolsep}{5pt}
\renewcommand{\arraystretch}{1.16}
\setlength{\LTpre}{0.25em}
\setlength{\LTpost}{0.6em}
\setlength{\emergencystretch}{2em}
\widowpenalty=10000
\clubpenalty=10000
\providecommand{\tightlist}{\setlength{\itemsep}{0pt}\setlength{\parskip}{0pt}}
\begin{document}
{\sffamily\small DASE7506\enspace\textbar\enspace Research report}\par
{\sffamily\bfseries\LARGE TITLE\par}
\vspace{0.2em}
"""
MATH = {"→": r"\ensuremath{\rightarrow}", "≥": r"\ensuremath{\geq}",
        "≤": r"\ensuremath{\leq}", "≈": r"\ensuremath{\approx}", "−": r"\ensuremath{-}",
        "±": r"\ensuremath{\pm}", "×": r"\ensuremath{\times}",
        "·": r"\textperiodcentered{}", "§": r"\S{}", "–": "--", "—": "---",
        "’": "'", "‘": "`", "“": "``", "”": "''", "…": r"\ldots{}"}


def convert(text, *formats):
    return subprocess.run(["pandoc", "--wrap=none", *formats], input=text,
                          text=True, capture_output=True, check=True).stdout


def resolve_links(node):
    if isinstance(node, list):
        for child in node:
            resolve_links(child)
    elif isinstance(node, dict):
        if node.get("t") == "Link":
            destination = node["c"][-1]
            target = destination[0]
            if not target.startswith(("https://", "#")):
                path = (REPORT.parent / target).resolve(strict=True)
                relative = path.relative_to(ROOT)
                if relative.parts[0] not in {"docs", "scripts", "results", "protocol", "src", "tests"}:
                    raise ValueError(f"Unexpected linked file {relative}")
                destination[0] = REMOTE + quote(relative.as_posix())
        for child in node.values():
            resolve_links(child)


def render():
    ast = json.loads(convert(REPORT.read_text(), "-f", "gfm", "-t", "json"))
    heading = ast["blocks"].pop(0)
    if heading["t"] != "Header" or heading["c"][0] != 1:
        raise ValueError("Report needs a title heading")
    title_ast = {**ast, "blocks": [{"t": "Plain", "c": heading["c"][2]}]}
    title = convert(json.dumps(title_ast), "-f", "json", "-t", "latex").strip()
    resolve_links(ast)
    for block in ast["blocks"]:
        if block["t"] == "Header":
            block["c"][0] = max(1, block["c"][0] - 1)
        elif block["t"] == "Table":
            columns = block["c"][2]
            head = block["c"][3][1][0][1][0][-1][0]["c"]
            label = " ".join(item["c"] for item in head if item["t"] == "Str")
            widths = {
                "Type": [0.12, 0.25, 0.18, 0.21, 0.24],
                "Formal Add": [0.18, 0.39, 0.43],
            }.get(label)
            if widths is None or len(widths) != len(columns):
                widths = [1 / len(columns)] * len(columns)
            for column, width in zip(columns, widths):
                column[1] = {"t": "ColWidth", "c": width}
    body = convert(json.dumps(ast), "-f", "json", "-t", "latex")
    for literal, rendered in MATH.items():
        body = body.replace(literal, rendered)
    # Provenance and reproduction commands have long monospace spans. Keep the
    # prose legible without justifying the visible spaces around commands.
    body = re.sub(r"^Run (\\texttt.*)$", lambda m: r"{\raggedright Run " + m[1] + r"\par}",
                  body, flags=re.MULTILINE)
    # House style also applies to longtable heads after page breaks.
    body = re.sub(r"(\\begin\{longtable\})", r"\\begingroup\\small\n\1", body)
    body = body.replace(r"\end{longtable}", "\\end{longtable}\n\\endgroup")
    return PREAMBLE.replace("TITLE", title) + body + "\n\\end{document}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["tectonic", "latexmk"], default="tectonic")
    parser.add_argument("--offline", action="store_true", help="Use only cached packages in Tectonic")
    args = parser.parse_args()
    source = render().encode()
    with TemporaryDirectory() as name:
        work = Path(name)
        archive = work / "overleaf_project.zip"
        # Fixed ZipInfo date and SOURCE_DATE_EPOCH keep rebuilds comparable.
        with ZipFile(archive, "w") as bundle:
            bundle.writestr(ZipInfo("main.tex", (2026, 12, 2, 0, 0, 0)), source, compress_type=ZIP_DEFLATED)
        unpacked = work / "unpacked"
        with ZipFile(archive) as bundle:
            assert bundle.namelist() == ["main.tex"] and bundle.read("main.tex") == source
            bundle.extractall(unpacked)
        command = (["tectonic", "--keep-logs"] + (["--only-cached"] if args.offline else []) + ["main.tex"]
                   if args.engine == "tectonic" else ["latexmk", "-pdf", "-halt-on-error", "main.tex"])
        env = {**os.environ, "SOURCE_DATE_EPOCH": "1796169600", "FORCE_SOURCE_DATE": "1"}
        subprocess.run(command, cwd=unpacked, env=env, check=True)
        log_path = unpacked / "main.log"
        log = log_path.read_text(errors="replace")
        if re.search(r"Missing character:|Overfull \\hbox \(([1-9]\d|\d{3,})", log):
            raise RuntimeError("Typesetting warning needs review: " +
                               "\n".join(line for line in log.splitlines() if "Overfull" in line or "Missing character" in line))
        OUTPUT.mkdir(exist_ok=True, parents=True)
        for artifact, filename in ((unpacked / "main.tex", "main.tex"), (unpacked / "main.pdf", "report.pdf"),
                                   (archive, "overleaf_project.zip")):
            shutil.copyfile(artifact, OUTPUT / filename)


if __name__ == "__main__":
    main()
