"""Bounded authorized 12-clip GMDCSA24 download, pinned to a public commit."""
import hashlib,json
from pathlib import Path
from urllib.request import urlopen

COMMIT="5abac7693229900cf80f722e878fbb119211fc1c"
BASE=f"https://raw.githubusercontent.com/ekramalam/GMDCSA24-A-Dataset-for-Human-Fall-Detection-in-Videos/{COMMIT}/"
FILES={1:{"ADL":[11,15],"Fall":[3,5]},2:{"ADL":[4,9],"Fall":[7,9]},3:{"ADL":[5,7],"Fall":[3,16]}}
root=Path("data/public_video_smoke_gmdcsa24_20261005_approved");root.mkdir(parents=True,exist_ok=False)
records=[]
def fetch(remote,local,limit):
    url=BASE+remote
    with urlopen(url,timeout=45) as response:data=response.read(limit+1)
    if len(data)>limit:raise ValueError("download exceeded explicit size limit")
    local.parent.mkdir(parents=True,exist_ok=True);local.write_bytes(data)
    records.append({"url":url,"file":str(local.relative_to(root)),"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()})
    (root/"provenance.json").write_text(json.dumps({"commit":COMMIT,"source":"https://github.com/ekramalam/GMDCSA24-A-Dataset-for-Human-Fall-Detection-in-Videos","split":"Subject 1 development; Subjects 2/3 held out diagnostics; no tuning/training","status":"in_progress","files":records},indent=2))
fetch("LICENSE",root/"LICENSE",100000)
if "MIT License" not in (root/"LICENSE").read_text():raise RuntimeError("unexpected license; review required")
for subject,groups in FILES.items():
    for kind,clips in groups.items():
        fetch(f"Subject%20{subject}/{kind}.csv",root/f"subject_{subject}"/f"{kind}.csv",1000000)
        for clip in clips:
            fetch(f"Subject%20{subject}/{kind}/{clip:02d}.mp4",root/f"subject_{subject}"/kind/f"{clip:02d}.mp4",15000000)
            print(f"saved subject{subject}/{kind}/{clip:02d}",flush=True)
manifest=json.loads((root/"provenance.json").read_text());manifest["status"]="complete"
(root/"provenance.json").write_text(json.dumps(manifest,indent=2))
print(f"COMPLETE {len(records)} files, {sum(r['bytes'] for r in records)} bytes")
