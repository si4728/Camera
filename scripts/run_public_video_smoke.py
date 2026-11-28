"""Pinned 12-clip diagnostic, fixed existing policy, explicit visual calibration only."""
from collections import Counter
from contextlib import redirect_stdout
import csv,json
from pathlib import Path
from edge_vision.offline_video import main

data=Path("data/public_video_smoke_gmdcsa24_20261005_approved")
output=Path("analysis/public_video_judgment_20261005");output.mkdir(exist_ok=False)
# Coarse visually reviewed initial/later upright windows; not automatic GT labels.
references={"subject_1/ADL/11":(0,.8),"subject_1/ADL/15":(0,.5),"subject_1/Fall/03":None,"subject_1/Fall/05":(0,.8),
    "subject_2/ADL/04":(0,.4),"subject_2/ADL/09":(0,1.2),"subject_2/Fall/07":(0,.3),"subject_2/Fall/09":(0,.4),
    "subject_3/ADL/05":(.7,1.8),"subject_3/ADL/07":(0,.3),"subject_3/Fall/03":(0,.6),"subject_3/Fall/16":(0,.4)}
results=[]
for path in sorted(data.glob("subject_*/*/*.mp4")):
    key=path.relative_to(data).with_suffix("").as_posix();reference=references[key]
    destination=output/key.replace("/","_")
    args=["--input",str(path),"--output",str(destination),"--config","config/cameras.json","--full-frame-roi","--record-video","--sample-fps","5"]
    if reference:args.extend(["--upright-reference-start",str(reference[0]),"--upright-reference-end",str(reference[1])])
    with (output/f"{destination.name}.log").open("x",encoding="utf-8") as log,redirect_stdout(log):main(args)
    report=json.loads((destination/"report.json").read_text(encoding="utf-8"));unknown=Counter();confirmed=0;frame_states=Counter()
    for line in (destination/"frames.jsonl").read_text(encoding="utf-8").splitlines():
        frame=json.loads(line)
        for posture in frame["judgment"]["postures"]:
            frame_states[posture["posture"]]+=1;confirmed+=int(posture["confirmed"])
            if posture["posture"]=="Unknown":unknown.update(posture["unknown_reasons"])
    with (path.parent.parent/(path.parent.name+".csv")).open(encoding="utf-8-sig",newline="") as file:
        annotation=next(row for row in csv.reader(file) if row and row[0].strip()==path.name)
    result={"clip":key,"split":"development" if key.startswith("subject_1/") else "held_out_diagnostic",
        "upright_reference_seconds":reference,"decoded_duration_seconds":report["duration_seconds"],"source_annotation_row":annotation,
        "timestamp_fallback_frames":report["timestamp_fallback_frames"],"posture_observations":dict(frame_states),"unknown_reasons":dict(unknown),"confirmed_fall_observations":confirmed,
        "object_observations":report["object_observations"],"saved_records":report["saved_records"],"recording":report["recording"],
        "models_unchanged":report["model_hashes_before"]==report["model_hashes_after"],"config_unchanged":report["config_sha256_before"]==report["config_sha256_after"]}
    results.append(result)
    (output/"summary.json").write_text(json.dumps({"scope":"12 clip visual diagnostic; oracle upright windows, fixed policy, no training/tuning; not field accuracy","results":results},ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"clip":key,"postures":dict(frame_states),"confirmed":confirmed,"saved_records":report["saved_records"]}),flush=True)
print("COMPLETE 12 clips; original license/annotations retained")
