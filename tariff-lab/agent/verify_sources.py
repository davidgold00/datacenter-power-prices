"""Verify all frozen source packets against downloaded original PDFs (Poppler needed)."""
import argparse
import hashlib
import re
import subprocess
from pathlib import Path
from review import case_data

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("case",choices=["indiana","kentucky","missouri"])
    parser.add_argument("pdf",type=Path)
    args=parser.parse_args()
    case=case_data(args.case)
    if hashlib.sha256(args.pdf.read_bytes()).hexdigest()!=case["pdf_sha256"]:
        raise SystemExit("Source PDF digest differs from archived vintage; do not regenerate silently.")
    text=subprocess.check_output(["pdftotext","-layout",str(args.pdf),"-"],text=True).split("\f")
    clauses=[]
    for page in case["pages"]:
        for j,block in enumerate(re.split(r"\n\s*\n",text[page-1].strip()),1):
            content=" ".join(block.split())
            if content: clauses.append({"id":f"p{page}-{j}","page":page,"text":content})
    if clauses!=case["clauses"]:
        raise SystemExit("Source text differs; check Poppler or source revision.")
    print(f"Verified {len(clauses)} archived paragraphs, {len(case['pages'])} pages.")
if __name__=="__main__":
    main()
