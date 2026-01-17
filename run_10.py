import sys
import pathlib
import subprocess

uuids = [
    "f876e05b-7c0e-4032-8d15-b378255fd780",
    "73d95f36-ed95-4192-b23b-0f67a3712969",
    "c1c6248a-b197-4707-ab01-1dfbd2782124",
    "a165fda3-cce9-4b06-ad89-6e99edcf041d",
    "c485b06f-1119-4836-ad03-63d895c7167b",
    "08d78b69-302c-47c4-986a-024284130ebc",
    "6d651d3b-8071-4b36-9d72-81109e7fd932",
    "a573c4a6-aac0-4aa6-99c3-74f25b6a6579",
    "229e701b-71b9-4035-84b9-67981fe6299b",
    "e01291eb-e1d3-4bea-a1a8-5f09a9b9f9cc",
]

outdir = pathlib.Path("extractions")
outdir.mkdir(exist_ok=True)

ok = 0
for u in uuids:
    print("Running:", u)
    r = subprocess.run(
        [sys.executable, "-m", "pipeline.query_and_extract",
         "--uuid", u, "--vector_dir", "vector_store",
         "--out", str(outdir / f"{u}.jsonl")]
    )
    ok += (r.returncode == 0)

print("done", len(uuids), "success", ok, "python_used", sys.executable)
