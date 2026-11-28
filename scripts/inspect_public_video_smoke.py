"""Full local decode and contact sheets; preserves source CSV rather than fixing it."""
import json
from pathlib import Path
import cv2,numpy as np

root=Path("data/public_video_smoke_gmdcsa24_20261005_approved")
output=Path("analysis/public_video_decode_20261005");output.mkdir(exist_ok=False)
rows=[];reports=[]
for path in sorted(root.glob("subject_*/*/*.mp4")):
    capture=cv2.VideoCapture(str(path));fps=capture.get(cv2.CAP_PROP_FPS);declared=capture.get(cv2.CAP_PROP_FRAME_COUNT)
    samples={};count=0;targets=[round(t*max(0,declared-1)) for t in (0,.15,.3,.45,.65,.9)]
    while True:
        ok,image=capture.read()
        if not ok:break
        if count in targets:
            thumb=cv2.resize(image,(320,180));canvas=np.full((212,320,3),245,np.uint8);canvas[:180]=thumb
            cv2.putText(canvas,f"{path.parent.parent.name}/{path.parent.name}/{path.stem} t={count/fps:.2f}",(3,200),cv2.FONT_HERSHEY_SIMPLEX,.43,(0,0,0),1)
            samples[count]=canvas
        count+=1
    capture.release()
    if count==0 or fps<=0:raise RuntimeError("local clip decode failed")
    ordered=[samples[t] for t in targets if t in samples]
    rows.append(np.hstack(ordered));reports.append({"file":str(path),"fps":fps,"declared_frames":declared,"decoded_frames":count,"duration_seconds":count/fps,
        "split":"development" if path.parent.parent.name=="subject_1" else "held_out_diagnostic","sample_times":[t/fps for t in targets]})
for start in (0,6):cv2.imwrite(str(output/f"contact_sheet_{start//6+1}.jpg"),np.vstack(rows[start:start+6]))
(output/"decode_report.json").write_text(json.dumps(reports,indent=2))
print(json.dumps(reports,indent=2))
