"""Run the full regression suite with a UTF-8 log and structured result."""
import argparse
import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log',type=Path,default=Path('artifacts/camera_enabled_full_tests_261203.log'))
    parser.add_argument('--output',type=Path,default=Path('artifacts/camera_enabled_verification_261203.json'))
    args=parser.parse_args()
    args.log.parent.mkdir(parents=True,exist_ok=True)
    suite=unittest.defaultTestLoader.discover('tests',top_level_dir='.')
    started=time.monotonic()
    with args.log.open('w',encoding='utf-8') as stream:
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    report={'date':'2026-12-03','executed':result.testsRun,
        'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
        'failures':[test.id() for test,_ in result.failures],
        'errors':[test.id() for test,_ in result.errors],
        'skipped':[(test.id(),reason) for test,reason in result.skipped],
        'elapsed_seconds':round(time.monotonic()-started,3),
        'log':str(args.log),'browser_click_verification':'not_run_browser_tool_initialization_failed',
        'production_restart_performed':False,'actual_camera_flags_changed_during_tests':False}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__':
    raise SystemExit(main())
