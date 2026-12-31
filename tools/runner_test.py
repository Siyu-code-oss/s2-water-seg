# -*- coding: utf-8 -*-
"""Formal test runner: each trained tag gets exactly one `--test --save-prob` run.

Usage: python runner_test.py --which base|ext [--cfgs RGB,A,B,C13] [--seeds 42,43,44]
- base: runs S2_spatial_v2/train.py --test --save-prob with --work run_v2 (default inside package).
- ext : runs S2_spatial_v2_ext/train.py --test --save-prob --work run_v2_ext.
Skips tags whose test/metrics.json already exists (never overwrites existing test dirs).
GPU workers pinned with CUDA_VISIBLE_DEVICES; progress in <WORK>/progress_test_<which>.json.
"""
import argparse, json, os, subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "S2_spatial_v2")
EXT = os.path.join(ROOT, "S2_spatial_v2_ext")
PY = os.environ.get("PYTHON", sys.executable)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--which", required=True, choices=("base", "ext"))
    ap.add_argument("--cfgs", default="")
    ap.add_argument("--seeds", default="42,43,44")
    ap.add_argument("--gpus", default="0,1,2,3")
    a = ap.parse_args()
    if a.which == "base":
        S2, W = BASE, os.path.join(BASE, "run_v2")
        cfgs = a.cfgs or "RGB,A,B,C13"
    else:
        S2, W = EXT, os.path.join(EXT, "run_v2_ext")
        cfgs = a.cfgs or "D,E,F"
    SCR = os.path.join(S2, "train.py")
    LOG = os.path.join(W, "test_logs")
    os.makedirs(LOG, exist_ok=True)
    tags = []
    for seed in map(int, a.seeds.split(",")):
        for cfg in cfgs.split(","):
            for fold in range(5):
                tags.append("%s_f%d_s%d" % (cfg, fold, seed))
    P = os.path.join(W, "progress_test_%s.json" % a.which)
    state = dict(which=a.which, total=len(tags), done=[], failed=[], running={}, pending=list(tags),
                 started=time.strftime("%Y-%m-%d %H:%M:%S"))
    lock = threading.Lock()

    def write():
        tmp = P + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(state, fh, indent=1)
        os.replace(tmp, P)

    write()

    def worker(gpu):
        while True:
            with lock:
                job = None
                for t in tags:
                    if t in state["done"] or t in state["failed"] or t in state["running"]:
                        continue
                    d = os.path.join(W, t)
                    if os.path.exists(os.path.join(d, "test", "metrics.json")):
                        state["done"].append(t)
                        if t in state["pending"]:
                            state["pending"].remove(t)
                        continue
                    if os.path.exists(os.path.join(d, "test")):
                        state["failed"].append(t)
                        if t in state["pending"]:
                            state["pending"].remove(t)
                        state.setdefault("notes", {})[t] = "existing test dir without metrics.json; not overwritten"
                        write()
                        continue
                    if not os.path.exists(os.path.join(d, "selection.json")):
                        # training output missing: record failure, do not test
                        state["failed"].append(t)
                        if t in state["pending"]:
                            state["pending"].remove(t)
                        state.setdefault("notes", {})[t] = "no selection.json (training output missing)"
                        write()
                        continue
                    cfg, fs, ss = t.split("_")
                    state["running"][t] = dict(gpu=gpu, start=time.strftime("%Y-%m-%d %H:%M:%S"))
                    job = (t, cfg, int(fs[1:]), int(ss[1:]))
                    break
                if job is None:
                    return
                if job[0] in state["pending"]:
                    state["pending"].remove(job[0])
                write()
            t, cfg, fold, seed = job
            cmd = [PY, SCR, "--cfg", cfg, "--fold", str(fold), "--seed", str(seed)]
            if a.which == "ext":
                cmd += ["--work", W]
            cmd += ["--test", "--save-prob"]
            env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(gpu), PYTHONUNBUFFERED="1")
            rc = -1
            for attempt in (1, 2):
                # if a previous attempt created an empty test dir without metrics, do not retry into it
                if attempt == 2 and os.path.exists(os.path.join(W, t, "test", "metrics.json")) is False and os.path.exists(os.path.join(W, t, "test")):
                    break
                with open(os.path.join(LOG, t + ".log"), "a") as lf:
                    try:
                        rc = subprocess.call(cmd, cwd=S2, stdout=lf, stderr=subprocess.STDOUT, env=env)
                    except Exception as e:
                        lf.write("runner exc %s\n" % e)
                        rc = -1
                if rc == 0 and os.path.exists(os.path.join(W, t, "test", "metrics.json")):
                    break
                time.sleep(5)
            with lock:
                state["running"].pop(t, None)
                if rc == 0 and os.path.exists(os.path.join(W, t, "test", "metrics.json")):
                    state["done"].append(t)
                else:
                    state["failed"].append(t)
                if len(state["done"]) == len(tags):
                    with open(os.path.join(W, "test_all_done_%s.json" % a.which), "w") as fh:
                        json.dump(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), failed=state["failed"]), fh)
                write()

    gpus = [int(g) for g in a.gpus.split(",")]
    if len(set(gpus)) != len(gpus) or min(gpus) < 0:
        ap.error("Provide distinct nonnegative device indices")
    ts = [threading.Thread(target=worker, args=(g,)) for g in gpus]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    state["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write()
    print("TEST RUNNER DONE", a.which, len(state["done"]), "failed", state["failed"], flush=True)
    if len(state["done"]) != len(tags):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
