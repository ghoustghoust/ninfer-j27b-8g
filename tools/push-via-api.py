# -*- coding: utf-8 -*-
"""GitHub 不可达时的整仓推送：走 api.github.com 的 Git Data API
blob -> tree -> commit -> ref，文件清单取自 git ls-files。"""
import base64, json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OWNER, REPO = "ghoustghoust", "ninfer-j27b-8g"
API = f"https://api.github.com/repos/{OWNER}/{REPO}/git"

def token():
    out = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n",
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("no token")

TOK = token()
import urllib.request
def api(url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET",
                                 headers={"Authorization": f"Bearer {TOK}",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

files = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT).stdout.split()
files = [f for f in files if f.strip()]
print(f"{len(files)} files")

# 1) blobs
tree = []
for i, f in enumerate(files):
    p = ROOT / f
    content = p.read_bytes()
    b = api(f"{API}/blobs", {"content": base64.b64encode(content).decode(), "encoding": "base64"})
    mode = "100755" if f.endswith(".bat") else "100644"
    tree.append({"path": f, "mode": mode, "type": "blob", "sha": b["sha"]})
    print(f"  blob {i+1}/{len(files)}: {f}")

# 2) tree
t = api(f"{API}/trees", {"tree": tree})
print("tree:", t["sha"][:12])

# 3) commit（空仓库无 parent）
c = api(f"{API}/commits", {
    "message": "Bonsai 2.5 27B (j27b) x ninfer KVMem on RTX 5060 Ti 8G: migrate to single 2.5 artifact, 3 tiers, monitor console, pelican benchmarks",
    "tree": t["sha"],
    "parents": [],
})
print("commit:", c["sha"][:12])

# 4) ref
r = api(f"{API}/refs", {"ref": "refs/heads/main", "sha": c["sha"]})
print("ref:", r["ref"], "->", r["object"]["sha"][:12])
print("DONE: https://github.com/" + OWNER + "/" + REPO)
