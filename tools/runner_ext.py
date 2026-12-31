# -*- coding: utf-8 -*-
"""E1b extension queue runner: configs D,E,F x 5 folds x 3 seeds = 45 jobs.

Only workers specified by --wait-gpus wait for run_v2/e1b_all_done.json.
Outputs go to S2_spatial_v2_ext/run_v2_ext/<tag>/ ; logs in run_v2_ext/logs/<tag>.log ;
progress in run_v2_ext/progress_e1b_ext.json ; completion marker run_v2_ext/ext_all_done.json.
"""
import argparse, json, os, subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S2 = os.path.join(ROOT, "S2_spatial_v2_ext")
WORK = os.path.join(S2, "run_v2_ext")
BASE_DONE = os.path.join(ROOT, "S2_spatial_v2", "run_v2", "e1b_all_done.json")
PY = os.environ.get("PYTHON", sys.executable)
SCR = os.path.join(S2, "train.py")
CFGS = ["D", "E", "F"]
SEEDS = [42, 43, 44]
LOGDIR = os.path.join(WORK, "logs")


def jobs():
    return ["%s_f%d_s%d" % (cfg, fold, seed) for cfg in CFGS for seed in SEEDS for fold in range(5)]


def write(state):
    tmp = os.path.join(WORK, "progress_e1b_ext.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, os.path.join(WORK, "progress_e1b_ext.json"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpus", default="0,1,2,3")
    ap.add_argument("--wait-gpus", default="0",
                    help="GPUs whose worker waits until baseline queue is done (comma list, default 0)")
    a = ap.parse_args()
    wait_gpus = {int(g) for g in a.wait_gpus.split(",") if g.strip() != ""}
    gpus = [int(g) for g in a.gpus.split(",")]
    if len(set(gpus)) != len(gpus) or min(gpus) < 0:
        ap.error("Provide distinct nonnegative device indices")
    os.makedirs(LOGDIR, exist_ok=True)
    J = jobs()
    state = dict(total=45, configs=CFGS, done=[], failed=[], running={},
                 pending=list(J), waiting_baseline=not os.path.exists(BASE_DONE),
                 wait_gpus=sorted(wait_gpus), gpus=gpus,
                 started=time.strftime("%Y-%m-%d %H:%M:%S"))
    write(state)
    lock = threading.Lock()

    def worker(gpu):
        if gpu in wait_gpus:
            while not os.path.exists(BASE_DONE):
                time.sleep(15)
            with lock:
                if not state.get("baseline_done_seen"):
                    state["baseline_done_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    state["waiting_baseline"] = False
                    write(state)
        while True:
            with lock:
                job = None
                for t in J:
                    if t in state["done"] or t in state["failed"] or t in state["running"]:
                        continue
                    d = os.path.join(WORK, t)
                    if os.path.exists(d):
                        if os.path.exists(os.path.join(d, "selection.json")):
                            state["done"].append(t)
                            if t in state["pending"]:
                                state["pending"].remove(t)
                            continue
                        state["failed"].append(t)
                        if t in state["pending"]:
                            state["pending"].remove(t)
                        state.setdefault("notes", {})[t] = "existing incomplete dir; not overwritten"
                        write(state)
                        continue
                    cfg, fs, ss = t.split("_")
                    state["running"][t] = dict(gpu=gpu, start=time.strftime("%Y-%m-%d %H:%M:%S"))
                    job = (t, cfg, int(fs[1:]), int(ss[1:]))
                    break
                if job is None:
                    return
                if job[0] in state["pending"]:
                    state["pending"].remove(job[0])
                write(state)
            t, cfg, fold, seed = job
            log = os.path.join(LOGDIR, t + ".log")
            env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(gpu), PYTHONUNBUFFERED="1")
            rc = -1
            for attempt in (1, 2):
                with open(log, "a") as lf:
                    try:
                        rc = subprocess.call([PY, SCR, "--cfg", cfg, "--fold", str(fold), "--seed", str(seed),
                                              "--work", WORK],
                                             cwd=S2, stdout=lf, stderr=subprocess.STDOUT, env=env)
                    except Exception as e:
                        lf.write("runner exc %s\n" % e)
                        rc = -1
                if rc == 0 and os.path.exists(os.path.join(WORK, t, "selection.json")):
                    break
                time.sleep(10)
            with lock:
                state["running"].pop(t, None)
                if rc == 0 and os.path.exists(os.path.join(WORK, t, "selection.json")):
                    state["done"].append(t)
                else:
                    state["failed"].append(t)
                if len(state["done"]) == len(J):
                    with open(os.path.join(WORK, "ext_all_done.json"), "w") as fh:
                        json.dump(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), failed=state["failed"]), fh)
                write(state)

    ts = [threading.Thread(target=worker, args=(g,)) for g in gpus]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    state["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write(state)
    print("EXT RUNNER DONE", len(state["done"]), "failed", state["failed"], flush=True)
    if len(state["done"]) != len(J):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
