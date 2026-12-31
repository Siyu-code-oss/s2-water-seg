# -*- coding: utf-8 -*-
"""Train four input configurations over five folds and three seeds.

Each requested device runs one worker. Existing selections are skipped.
See run_v2/progress_e1b.json and run_v2/logs/<tag>.log.
"""
import argparse, json, os, subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S2 = os.path.join(ROOT, "S2_spatial_v2")
WORK = os.path.join(S2, "run_v2")
PY = os.environ.get("PYTHON", sys.executable)
SCR = os.path.join(S2, "train.py")
PILOT = []
CFGS = ["RGB", "A", "B", "C13"]
SEEDS = [42, 43, 44]
LOGDIR = os.path.join(WORK, "logs")


def jobs():
    out = []
    for seed in SEEDS:
        for cfg in CFGS:
            for fold in range(5):
                t = "%s_f%d_s%d" % (cfg, fold, seed)
                out.append((t, cfg, fold, seed))
    return out

def tag(cfg, fold, seed):
    return "%s_f%d_s%d" % (cfg, fold, seed)

def write(state):
    tmp = os.path.join(WORK, "progress_e1b.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, os.path.join(WORK, "progress_e1b.json"))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpus", default="0,1,2,3", help="Comma-separated CUDA device indices")
    arg = parser.parse_args()
    items = [x.strip() for x in arg.gpus.split(",")]
    if not all(x.isdecimal() for x in items):
        parser.error("Specify at least one nonnegative GPU index")
    gpus = [int(x) for x in items]
    if len(set(gpus)) != len(gpus):
        parser.error("Repeated GPU indices")
    os.makedirs(LOGDIR, exist_ok=True)
    J = jobs()
    state = dict(total=60, pilot=PILOT, done=[], failed=[], running={},
                 pending=[t for t, *_ in J],
                 started=time.strftime("%Y-%m-%d %H:%M:%S"))
    lock = threading.Lock()

    def worker(gpu):
        while True:
            with lock:
                job = None
                for t, cfg, fold, seed in J:
                    if t in state["done"] or t in state["failed"] or t in state["running"]:
                        continue
                    d = os.path.join(WORK, t)
                    if os.path.exists(os.path.join(d, "selection.json")):
                        # existing completed run (e.g. started earlier) -> skip
                        state["done"].append(t)
                        if t in state["pending"]:
                            state["pending"].remove(t)
                        continue
                    state["running"][t] = dict(gpu=gpu, start=time.strftime("%Y-%m-%d %H:%M:%S"))
                    job = (t, cfg, fold, seed)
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
                        rc = subprocess.call([PY, SCR, "--fold", str(fold), "--seed", str(seed), "--cfg", cfg],
                                             cwd=S2, stdout=lf, stderr=subprocess.STDOUT, env=env)
                    except Exception as e:
                        lf.write("runner exc %s\n" % e); rc = -1
                if rc == 0 and os.path.exists(os.path.join(WORK, t, "selection.json")):
                    break
                time.sleep(10)
            with lock:
                state["running"].pop(t, None)
                if rc == 0 and os.path.exists(os.path.join(WORK, t, "selection.json")):
                    state["done"].append(t)
                else:
                    state["failed"].append(t)
                write(state)

    ts = [threading.Thread(target=worker, args=(g,)) for g in gpus]
    for t in ts: t.start()
    for t in ts: t.join()
    if len(state["done"]) == len(J):
        with open(os.path.join(WORK, "e1b_all_done.json"), "w") as fh:
            json.dump(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), failed=state["failed"]), fh)
    state["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write(state)
    print("RUNNER DONE", len(state["done"]), "failed", state["failed"], flush=True)

    if len(state["done"]) != len(J):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
