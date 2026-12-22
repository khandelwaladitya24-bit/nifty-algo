"""The locked `test` command, the no-trade calendars and the reference data around it (rulebook v2, round 2).
Every price here is SYNTHETIC, in a temporary folder that looks like the repo; nothing is read from real data."""
import glob
import json
import os
import shutil
from datetime import date, timedelta

import pandas as pd
import pytest

from algo import research
from algo.config import AlgoConfig
from algo.contracts import ContractMaster
from algo.instruments import trade_expiry
from algo.reference import calendar_fingerprint, expiry_weekday_on, load_event_days, reference_fingerprint
from algo.rulebook import Rulebook
from algo.run import build_engine
from algo.run import main as run_main
from algo.strategies.base import ExitPlan, LegSpec, TradeIntent
from algo.synthetic_options import option_candles
from smc_engine import event_study, locked_window
from smc_engine.synthetic import random_walk_minutes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V2 = "config/rulebook_v2.json"
real_locks = research.TEST_LOCKS
SPLIT = dict(train=["2025-01-06", "2025-02-07"], validation=["2025-02-10", "2025-02-28"], test=["2025-03-03", "2025-03-13"])

WALK = dict(train=["2021-06-01", "2021-07-02"], validation=["2021-07-05", "2021-07-23"], test=["2021-07-26", "2021-08-06"])


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """A made-up 'real' spot file (56 sessions) and option candles for its made-up test window."""
    d = tmp_path_factory.mktemp("data")
    df = random_walk_minutes(56, seed=9, start_date=date(2025, 1, 6))
    spot = df.assign(datetime=df.ts)[["datetime", "open", "high", "low", "close"]]
    spot.to_csv(d / "spot.csv", index=False)
    spot.iloc[:-1].to_csv(d / "other_spot.csv", index=False)
    (d / "options").mkdir()
    test = df[df.ts.dt.date >= date(2025, 2, 27)]
    opt = option_candles(test, Rulebook.load(os.path.join(ROOT, "config/rulebook_v1.json")).algo_config(), 4)
    for e, g in opt.groupby("expiry"):
        g.to_csv(d / "options" / f"{e}.csv", index=False)
    return d


@pytest.fixture
def repo(files, tmp_path, monkeypatch):
    """The config folder with made-up frozen windows, verified reference rows, and its own lock folder."""
    shutil.copytree(os.path.join(ROOT, "config"), tmp_path / "config")
    for v in ("v1", "v2"):
        (tmp_path / "config" / f"windows_{v}.json").write_text(json.dumps(dict(windows=SPLIT, embargo_days=1)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(research, "TEST_LOCKS", str(tmp_path / "config" / "test_runs"))
    monkeypatch.setattr(research, "OLD_LOCKS", str(tmp_path / "research" / "locks"))
    monkeypatch.setattr(research, "unverified_in", lambda lo, hi: [])
    monkeypatch.setattr(locked_window, "FIRST", date.fromisoformat(SPLIT["test"][0]))
    monkeypatch.setattr(locked_window, "LAST", date.fromisoformat(SPLIT["test"][1]))
    monkeypatch.setattr(locked_window, "TRAIN", tuple(map(date.fromisoformat, SPLIT["train"])))
    monkeypatch.setattr(locked_window, "VALIDATION", tuple(map(date.fromisoformat, SPLIT["validation"])))
    monkeypatch.setattr(locked_window, "SPOT_SHA", None)          # made-up spot files
    return tmp_path


def run_test(files, *extra, rulebook=V2, spot="spot.csv", out="research"):
    research.main(["test", "--rulebook", rulebook, "--spot", str(files / spot), "--options", str(files / "options"),
                   "--confirm-single-run", "--out", out, *extra])


def meet_conditions(files, rulebook=V2, spot="spot.csv", out="research", options=None, **change):
    """Write the status files that stage1, stage2 --stress and stability leave behind."""
    a = research.argparse.Namespace(synthetic=0, spot=str(files / spot), options=str(options or files / "options"), futures_proxy=False, windows=None,
                                    timestamp_is_end=False, seed=7, out=out)
    d = research.Data(a, Rulebook.load(rulebook))
    facts = {"gate1": "PASS", "stress": sorted(research.STRESS), "prices": "option data",
             "metric": "mean net R (options)", **change}
    research.write_status(d, d.rb, out, "stage1", "train+validation", gate1=facts["gate1"])
    research.write_status(d, d.rb, out, "stage2_validation", "validation", stress=facts["stress"], prices=facts["prices"])
    research.write_status(d, d.rb, out, "stability", "train+validation", metric=facts["metric"], positive_share=0.7)


def locks(repo):
    return glob.glob(str(repo / "**" / "test_*.lock"), recursive=True)


# ---- the conditions ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("change,said", [
    (dict(gate1="FAIL"), "Gate 1"), (dict(gate1="INCONCLUSIVE (sample too small)"), "Gate 1"),
    (dict(stress=[]), "stress tests"), (dict(stress=["spread_x2"]), "stress tests"),
    (dict(prices="modelled"), "modelled option prices"), (dict(metric="mean spot R"), "option prices"),
])
def test_each_condition_is_checked_and_a_refusal_uses_nothing_up(files, repo, change, said):
    meet_conditions(files, **change)
    with pytest.raises(SystemExit, match=f"has not been used(.|\n)*{said}"):
        run_test(files)
    assert not locks(repo) and not glob.glob("research/TEST_*")


@pytest.mark.parametrize("rulebook", [V2, "config/rulebook_v1.json"])
def test_nothing_run_yet_is_refused_for_every_rulebook(files, repo, rulebook):
    with pytest.raises(SystemExit) as e:
        run_test(files, rulebook=rulebook)
    assert all(w in str(e.value) for w in ("Gate 1", "stage 2", "stability")) and not locks(repo)


def test_status_of_another_spot_file_rulebook_or_split_does_not_count(files, repo):
    meet_conditions(files, spot="other_spot.csv")                               # same rulebook, another data file
    with pytest.raises(SystemExit, match="Gate 1"):
        run_test(files)
    meet_conditions(files)
    raw = json.loads(open(V2).read())
    raw["revision"] += " edited"
    open(V2, "w").write(json.dumps(raw))
    with pytest.raises(SystemExit, match="Gate 1"):                             # same data file, another rulebook hash
        run_test(files)
    shutil.copy(os.path.join(ROOT, V2), V2)
    (repo / "mine.json").write_text(json.dumps(dict(windows={**SPLIT, "train": ["2025-01-13", "2025-02-07"]}, embargo_days=1)))
    a = research.argparse.Namespace(synthetic=0, spot=str(files / "spot.csv"), options="x", futures_proxy=False,
                                    windows="mine.json", timestamp_is_end=False, seed=7, out="research")
    d = research.Data(a, Rulebook.load(V2))
    research.write_status(d, d.rb, "research", "stage1", "train+validation", gate1="PASS")
    with pytest.raises(SystemExit, match="Gate 1"):                             # Gate 1 passed on another split
        run_test(files)
    assert not locks(repo)


def test_shifted_bars_and_missing_test_days_are_refused_before_the_lock(files, repo):
    meet_conditions(files)
    with pytest.raises(SystemExit, match="Gate 1"):                             # the same file read another way
        run_test(files, "--timestamp-is-end")
    pd.read_csv(files / "spot.csv").query("datetime < '2025-03-01'").to_csv(repo / "short.csv", index=False)
    meet_conditions(repo, spot="short.csv", options=files / "options")
    with pytest.raises(SystemExit, match="has not been used: the spot data has no day"):
        research.main(["test", "--rulebook", V2, "--spot", "short.csv", "--options", str(files / "options"), "--confirm-single-run"])
    assert not locks(repo)


def test_flags_that_go_around_a_rule_are_refused(files, repo, monkeypatch):
    meet_conditions(files)
    for flag in (["--accept-unverified-reference"], ["--windows", "config/windows_v1.json"], ["--futures-proxy"]):
        with pytest.raises(SystemExit, match=f"refusing(.|\n)*{flag[0]}"):
            run_test(files, *flag)
    with pytest.raises(SystemExit, match="real option prices"):
        research.main(["test", "--rulebook", V2, "--spot", str(files / "spot.csv"), "--confirm-single-run"])
    monkeypatch.undo()
    os.chdir(repo)
    monkeypatch.setattr(research, "TEST_LOCKS", str(repo / "config" / "test_runs"))
    monkeypatch.setattr(locked_window, "FIRST", date.fromisoformat(SPLIT["test"][0]))
    monkeypatch.setattr(locked_window, "LAST", date.fromisoformat(SPLIT["test"][1]))
    monkeypatch.setattr(locked_window, "TRAIN", tuple(map(date.fromisoformat, SPLIT["train"])))
    monkeypatch.setattr(locked_window, "VALIDATION", tuple(map(date.fromisoformat, SPLIT["validation"])))
    monkeypatch.setattr(locked_window, "SPOT_SHA", None)          # made-up spot files
    with pytest.raises(SystemExit, match="reference row not verified: (.|\n)*lot_size"):    # the shipped file is unverified
        run_test(files)
    assert not locks(repo)


# ---- one run in total ----------------------------------------------------------------------------------------------
def test_crash_rerun_and_one_run_in_total(files, repo, monkeypatch, capsys):
    open("config/windows_v2.json", "w").write(json.dumps(dict(windows=SPLIT, embargo_days=4)))      # not what the rulebook says
    meet_conditions(files)
    real, calls = research.run_stress, []

    def crash(*a, **k):
        calls.append(1)
        raise RuntimeError("power cut")
    monkeypatch.setattr(research, "run_stress", crash)
    with pytest.raises(RuntimeError):
        run_test(files)
    (lock,) = locks(repo)
    rec = json.load(open(lock))
    assert os.path.basename(lock) == "test_2025-03-03_2025-03-13.lock" and rec["started"] and rec["finished"] is None
    assert rec["rulebook"] == Rulebook.load(V2).hash and rec["spot_sha"] == research.file_sha(str(files / "spot.csv"))
    assert not glob.glob("research/TEST_*") and "VERDICT" not in capsys.readouterr().out     # nothing was shown

    with pytest.raises(SystemExit, match="--rerun-after-crash"):                # no reason given
        run_test(files)
    with pytest.raises(SystemExit, match="--rerun-after-crash"):
        run_test(files, "--rerun-after-crash", " ")
    raw = json.loads(open(V2).read())
    raw["revision"] += " edited"
    open("config/edited.json", "w").write(json.dumps(raw))
    for kw in (dict(rulebook="config/edited.json"), dict(rulebook="config/rulebook_v1.json"), dict(spot="other_spot.csv")):
        with pytest.raises(SystemExit, match="Only that rulebook and that file"):
            run_test(files, "--rerun-after-crash", "power cut", **kw)
    shutil.copytree(files / "options", "other_options")
    with open(sorted(glob.glob("other_options/*.csv"))[0], "a") as f:
        f.write("\n")                                                           # the same names, one file a byte longer
    with pytest.raises(SystemExit, match="used other option files"):
        run_test(files, "--options", "other_options", "--rerun-after-crash", "power cut")
    assert json.load(open(lock)) == rec and len(calls) == 1                     # none of these started anything

    monkeypatch.setattr(research, "run_stress", real)
    run_test(files, "--rerun-after-crash", "power cut")
    done, report = json.load(open(lock)), open("research/TEST_report.md").read()
    assert done["finished"] and done["reruns"][0]["reason"] == "power cut"
    assert "power cut" in report and "final for this test window" in report and "REHEARSAL" not in report
    assert "window test: 2025-03-04 to 2025-03-13" in report                    # one day of embargo: the rulebook's number
    assert "VERDICT" in capsys.readouterr().out

    meet_conditions(files, out="elsewhere")
    meet_conditions(files, rulebook="config/edited.json")
    for kw in (dict(), dict(out="elsewhere"), dict(rulebook="config/edited.json"), dict(rulebook="config/rulebook_v1.json")):
        for extra in ([], ["--rerun-after-crash", "again"]):
            with pytest.raises(SystemExit, match="already run"):
                run_test(files, *extra, **kw)
    for f in glob.glob("research/TEST_*"):
        os.remove(f)                                                            # moving the report away changes nothing
    with pytest.raises(SystemExit, match="already run"):
        run_test(files, "--rerun-after-crash", "again")


def test_a_run_that_left_a_result_cannot_be_started_again(files, repo, monkeypatch):
    meet_conditions(files)
    monkeypatch.setattr(research, "run_stress", lambda *a, **k: {})
    monkeypatch.setattr(research, "log_variant", lambda *a, **k: 1 / 0)         # stops after the report is on disk
    with pytest.raises(ZeroDivisionError):
        run_test(files)
    assert os.path.exists("research/TEST_report.md")
    with pytest.raises(SystemExit, match="already run"):
        run_test(files, "--rerun-after-crash", "crashed", out="elsewhere")


def test_the_lock_is_kept_where_git_tracks_it(files, repo):
    assert os.path.relpath(real_locks, ROOT) == os.path.join("config", "test_runs")
    with open(os.path.join(ROOT, ".gitignore")) as f:
        assert not any(x.startswith(("config", "*")) or "lock" in x for x in f.read().split())
    os.makedirs(research.OLD_LOCKS)                                             # a lock left by v1's tagged code still counts
    open(os.path.join(research.OLD_LOCKS, "test_074c0db0951df911.lock"), "w").write("run at 2026-12-01T10:00:00")
    meet_conditions(files)
    with pytest.raises(SystemExit, match="already run"):
        run_test(files)


def test_a_window_that_shares_days_is_the_same_test(files, repo):
    meet_conditions(files)
    os.makedirs(research.TEST_LOCKS)
    for name, stops in (("test_2024-01-01_2025-03-02.lock", False), ("test_2025-03-13_2025-12-31.lock", True)):
        path = os.path.join(research.TEST_LOCKS, name)
        open(path, "w").write(json.dumps(dict(started="earlier", finished="earlier")))
        if stops:
            with pytest.raises(SystemExit, match="already run"):
                run_test(files)
        else:
            with pytest.raises(SystemExit, match="no unfinished test run"):
                run_test(files, "--rerun-after-crash", "x")
        os.remove(path)


def test_only_the_test_command_opens_the_test_window(files, repo):
    """B2 of the review: the test window stays shut whatever the windows file, rulebook, strategy, profile or --out."""
    spot = str(files / "spot.csv")
    full = ["--spot", spot, "--options", str(files / "options")]
    wide = json.dumps(dict(windows={**SPLIT, "validation": ["2025-02-10", "2025-03-05"]}, embargo_days=1))
    (repo / "wide.json").write_text(wide)
    for v in ("v1", "v2"):                                                      # --windows
        with pytest.raises(SystemExit, match="refused: the validation window here is"):
            research.main(["stage1", *full, "--rulebook", f"config/rulebook_{v}.json", "--windows", "wide.json"])
    for c in ("stage1", "stage2", "sensitivity", "stability"):                  # a rulebook that names another windows file
        raw = json.loads(open(V2).read())
        raw["windows"]["frozen_file"] = "wide.json"
        open("config/mine.json", "w").write(json.dumps(raw))
        with pytest.raises(SystemExit, match="refused: the validation window here is"):
            research.main([c, *full, "--rulebook", "config/mine.json", "--out", "other"])
    for v in ("v1", "v2"):                                                      # the frozen file itself edited, another --out
        open(f"config/windows_{v}.json", "w").write(wide)
        with pytest.raises(SystemExit, match="refused: the validation window here is"):
            research.main(["stage1", *full, "--rulebook", f"config/rulebook_{v}.json", "--out", "new"])
    for args in (["--rulebook", V2], [], ["--profile", "research"], ["--strategies", "smc_buyer"],     # algo.run
                 ["--strategies", "orb_buyer", "--profile", "paper"]):
        with pytest.raises(SystemExit, match="untouched test window"):
            run_main(["--data", spot, "--out", "o", *args])
    with pytest.raises(SystemExit, match="untouched test window"):              # the event study
        event_study.main(["--data", spot, "--out", "o"])
    assert not os.path.exists("o") and not glob.glob("**/*report*.md", recursive=True)      # nothing was computed or saved


def test_days_outside_the_test_window_stay_usable(files, repo):
    spot = pd.read_csv(files / "spot.csv")
    spot[spot.datetime >= "2025-03-14"].to_csv("later.csv", index=False)        # replays of the paper period
    spot[spot.datetime < "2025-01-20"].to_csv("early.csv", index=False)
    run_main(["--data", "later.csv", "--rulebook", V2, "--out", "o"])
    event_study.main(["--data", "early.csv", "--out", "e"])
    for v in ("v1", "v2"):                                                      # Stage 1 from the full spot file (README)
        research.main(["stage1", "--spot", str(files / "spot.csv"), "--rulebook", f"config/rulebook_{v}.json", "--out", v])
        assert "2025-01-06 to 2025-02-28" in open(f"{v}/stage1_report.md").read()
    research.main(["qa", "--spot", str(files / "spot.csv"), "--out", "q"])      # counts minutes, computes no signal
    assert os.path.exists("q/data_quality.md")


def test_windows_refuses_a_split_with_another_test_window(files, repo, monkeypatch):
    for v in ("v1", "v2"):
        os.remove(f"config/windows_{v}.json")
        cmd = ["windows", "--spot", str(files / "spot.csv"), "--rulebook", f"config/rulebook_{v}.json"]
        with pytest.raises(SystemExit, match="refused: the train window here is"):          # 56 days: another split
            research.main(cmd)
        split = lambda a, b: lambda *_: dict(windows={**SPLIT, "test": [a, b]}, embargo_days=1)
        monkeypatch.setattr(research, "compute_windows", split("2025-03-05", "2025-03-13"))
        with pytest.raises(SystemExit, match="refused: the test window here is .'2025-03-05'"):
            research.main(cmd)
        assert not os.path.exists(f"config/windows_{v}.json")
        monkeypatch.setattr(research, "compute_windows", split(*SPLIT["test"]))
        research.main(cmd)
        assert json.load(open(f"config/windows_{v}.json"))["windows"] == SPLIT
        monkeypatch.undo()
        monkeypatch.chdir(repo)
        monkeypatch.setattr(locked_window, "FIRST", date.fromisoformat(SPLIT["test"][0]))
        monkeypatch.setattr(locked_window, "LAST", date.fromisoformat(SPLIT["test"][1]))
        monkeypatch.setattr(locked_window, "TRAIN", tuple(map(date.fromisoformat, SPLIT["train"])))
        monkeypatch.setattr(locked_window, "VALIDATION", tuple(map(date.fromisoformat, SPLIT["validation"])))
        monkeypatch.setattr(locked_window, "SPOT_SHA", None)          # made-up spot files


def test_the_test_itself_runs_on_the_fixed_window_only(files, repo):
    open("config/windows_v2.json", "w").write(json.dumps(dict(windows={**SPLIT, "test": ["2025-03-05", "2025-03-13"]}, embargo_days=1)))
    meet_conditions(files)
    with pytest.raises(SystemExit, match="refused: the test window here is"):
        run_test(files)
    assert not locks(repo)


@pytest.mark.parametrize("name,dates", [("train", ["2025-01-20", "2025-02-07"]), ("validation", ["2025-02-10", "2025-02-27"])])
def test_train_and_validation_cannot_be_moved_either(files, repo, name, dates):
    """Otherwise their dates could be shifted until Gate 1 passes. Refused by every stage and by the test itself."""
    for v in ("v1", "v2"):
        open(f"config/windows_{v}.json", "w").write(json.dumps(dict(windows={**SPLIT, name: dates}, embargo_days=1)))
        for c in ("stage1", "stage2", "sensitivity", "stability"):
            with pytest.raises(SystemExit, match=f"refused: the {name} window here is"):
                research.main([c, "--spot", str(files / "spot.csv"), "--options", str(files / "options"), "--rulebook",
                               f"config/rulebook_{v}.json", "--out", "moved"])
        meet_conditions(files, rulebook=f"config/rulebook_{v}.json")
        with pytest.raises(SystemExit, match=f"refused: the {name} window here is"):
            run_test(files, rulebook=f"config/rulebook_{v}.json")
    assert not locks(repo)


def test_v2_accepts_only_the_frozen_spot_file(files, repo, monkeypatch):
    """The dates stay the same when days are cut out of the file, so v2's stages and the test check the file itself."""
    from algo.rulebook import file_sha
    monkeypatch.setattr(locked_window, "SPOT_SHA", file_sha(str(files / "spot.csv")))
    lines = open(files / "spot.csv").read().splitlines()
    cut = [x for x in lines if not x.startswith("2025-01-2")]                   # whole days missing inside train
    open("cut.csv", "w").write("\n".join(cut))
    opts = ["--options", str(files / "options"), "--rulebook", V2]
    for c in ("stage1", "stage2", "sensitivity", "stability"):
        with pytest.raises(SystemExit, match="refused: this spot file"):
            research.main([c, "--spot", "cut.csv", *opts, "--out", "cut"])
    os.remove("config/windows_v2.json")
    with pytest.raises(SystemExit, match="refused: this spot file"):
        research.main(["windows", "--spot", "cut.csv", *opts])
    shutil.copy("config/windows_v1.json", "config/windows_v2.json")
    meet_conditions(repo, spot="cut.csv", options=files / "options")
    with pytest.raises(SystemExit, match="refused: this spot file"):
        research.main(["test", "--spot", "cut.csv", *opts, "--confirm-single-run"])
    assert not locks(repo)
    research.main(["stage1", "--spot", str(files / "spot.csv"), "--rulebook", V2, "--out", "whole"])       # the right file runs
    research.main(["stage1", "--spot", "cut.csv", "--rulebook", "config/rulebook_v1.json", "--out", "v1"])  # v1 as tagged


def test_the_frozen_spot_file_is_named_the_same_everywhere():
    with open(os.path.join(ROOT, "config", "windows_v1.json")) as f:
        assert locked_window.SPOT_SHA == json.load(f)["spot_sha"] == \
            Rulebook.load(os.path.join(ROOT, V2)).raw["windows"]["spot_file"]["sha256_16"]


def test_the_test_needs_the_option_files_of_the_earlier_stages(files, repo):
    """A wrong --options folder may not use up the one run."""
    shutil.copytree(files / "options", repo / "fewer")
    os.remove(sorted(glob.glob(str(repo / "fewer" / "*.csv")))[0])
    meet_conditions(files, options=repo / "fewer")
    with pytest.raises(SystemExit, match="has not been used(.|\n)*stage 2 on validation used other option files(.|\n)*stability used"):
        run_test(files)
    assert not locks(repo)


def test_the_window_dates_agree_everywhere():
    with open(os.path.join(ROOT, "config", "windows_v1.json")) as f:
        split = json.load(f)["windows"]
    v1, v2 = split["test"], Rulebook.load(os.path.join(ROOT, V2)).raw["windows"]
    assert [str(locked_window.FIRST), str(locked_window.LAST)] == v2["test_window"] == v1
    assert dict(train=[str(d) for d in locked_window.TRAIN], validation=[str(d) for d in locked_window.VALIDATION]) \
        == v2["split"] == {k: split[k] for k in ("train", "validation")}
    for d, shut in ((date(2024, 12, 9), False), (date(2024, 12, 10), True), (date(2026, 7, 2), True), (date(2026, 7, 3), False)):
        if shut:
            with pytest.raises(SystemExit, match="untouched test window"):
                locked_window.keep_out([d])
        else:
            locked_window.keep_out([d])


def test_a_contract_file_is_refused_for_v2_on_real_data(files, repo):
    (repo / "c.csv").write_text("trade_date,expiry,strike,right,lot_size\n2025-01-06,2025-01-09,25000,CE,75\n")
    more = ["--spot", str(files / "spot.csv"), "--contracts", "c.csv"]
    for c in ("stage1", "stage2", "stability", "sensitivity", "test"):
        with pytest.raises(SystemExit, match="refused: --contracts"):
            research.main([c, "--rulebook", V2, "--options", str(files / "options"), *more])
    with pytest.raises(SystemExit, match="refused: --contracts"):
        run_main(["--data", str(files / "spot.csv"), "--rulebook", V2, "--contracts", "c.csv"])
    Rulebook.load("config/rulebook_v1.json").refuse_contract_file("c.csv")      # v1 as tagged


# ---- rehearsals ----------------------------------------------------------------------------------------------------
def test_a_rehearsal_lists_what_is_missing_and_goes_on_once(repo, capsys):
    out = repo / "reh"
    out.mkdir()
    (out / "windows_synthetic_56_9.json").write_text(json.dumps(dict(windows=WALK, embargo_days=1)))
    cmd = ["test", "--rulebook", V2, "--synthetic", "56", "--seed", "9", "--out", "reh", "--confirm-single-run"]
    research.main(cmd)
    txt = (out / "TEST_report.md").read_text()
    assert "REHEARSAL" in txt and "Gate 1 has not been passed" in txt and "VERDICT" in capsys.readouterr().out
    assert [os.path.relpath(x, out) for x in locks(repo)] == ["locks/test_2021-07-26_2021-08-06.lock"]
    with pytest.raises(SystemExit, match="already run"):
        research.main(cmd)


def test_stages_leave_the_status_files_the_test_reads(repo, monkeypatch):
    monkeypatch.setattr(locked_window, "FIRST", date(2021, 6, 1))                # made-up prices may carry any date
    (repo / "windows_synthetic_56_9.json").write_text(json.dumps(dict(windows=WALK, embargo_days=1)))
    base = ["--rulebook", V2, "--synthetic", "56", "--seed", "9", "--out", "."]
    h, st = Rulebook.load(V2).hash, lambda n: json.load(open(f"{n}_{Rulebook.load(V2).hash}.json"))
    research.main(["stage2", *base])
    assert st("stage2_validation")["stress"] == []
    for c in (["stage1"], ["stage2", "--stress"], ["stability"]):
        research.main(c + base)
    assert st("stage2_validation")["stress"] == sorted(research.STRESS) and st("stage2_validation")["prices"] == "modelled"
    for n in ("stage1", "stage2_validation", "stability"):
        assert st(n)["rulebook"] == h and st(n)["spot_sha"] == "synthetic-56-9" and st(n)["dates"][0] in ("2021-06-01", "2021-07-05")
    a = research.argparse.Namespace(synthetic=56, seed=9, out=".", options=None, windows=None)
    other = Rulebook.load(V2).variant(target_r=3.0)
    research.stage1(research.Data(a, Rulebook.load(V2)), "var", rb=other)       # a variant leaves its own record, not v2's
    assert [os.path.basename(x) for x in glob.glob("var/stage1_*.json")] == [f"stage1_{other.hash}.json"]
    fp = reference_fingerprint()
    for n in ("stage1", "stage2_validation", "stability"):
        assert fp in open(f"{n}_report.md").read()                              # v2 reports name the reference values
    research.main(["stage1", *base[2:]])
    assert "fingerprint" not in open("stage1_report.md").read()                  # v1's report is as it was


def test_stage2_intervals_use_the_frozen_bootstrap_seed(repo, monkeypatch):
    raw = json.loads(open(V2).read())
    raw["statistics"]["bootstrap_seed"] = 5
    open(V2, "w").write(json.dumps(raw))
    (repo / "windows_synthetic_56_9.json").write_text(json.dumps(dict(windows=WALK, embargo_days=1)))
    seen = []
    for name in ("mean_ci", "drawdown_mc"):
        monkeypatch.setattr(research, name, lambda *a, f=getattr(research, name), **k: (seen.append(k.get("seed")), f(*a, **k))[1])
    research.main(["stage2", "--rulebook", V2, "--synthetic", "56", "--seed", "9", "--out", "."])
    assert seen == [5, 5]


# ---- calendars -----------------------------------------------------------------------------------------------------
NEW = sorted(load_event_days(os.path.join(ROOT, "config", "no_trade_v2.csv")))


def test_extra_no_trade_days_reach_stage1_and_the_engine(repo):
    v1, v2 = Rulebook.load("config/rulebook_v1.json"), Rulebook.load(V2)
    assert len(NEW) == 23 and NEW[0] == date(2021, 10, 28) and date(2023, 11, 12) in NEW and NEW[-1] == date(2026, 6, 29)
    assert set(NEW) <= research.no_trade_days(v2) == v2.algo_config().no_trade_dates == v2.algo_config("paper").no_trade_dates
    assert not set(NEW) & v1.algo_config().no_trade_dates and not set(NEW) & research.no_trade_days(v1)


@pytest.mark.parametrize("name", ["event_days.csv", "nse_holidays.csv", "no_trade_v2.csv"])
def test_a_missing_or_edited_calendar_stops_v2(repo, name):
    path, rb2 = f"config/{name}", Rulebook.load(V2)
    text, tail = open(path).read(), ["--rulebook", V2, "--synthetic", "30"]
    todo = [lambda c=c: research.main([c, *tail]) for c in ("windows", "stage1", "stage2", "sensitivity", "stability", "test")]
    todo += [lambda: run_main(tail), lambda: run_main(["--profile", "research", *tail]), rb2.algo_config, rb2.no_trade_days]
    through = date.fromisoformat(rb2.raw["no_trade"]["calendar_fingerprints"]["through"])
    later = through + timedelta(days=1)
    open(path, "a").write(f"{later},a later date is allowed\n")
    assert later in rb2.no_trade_days()
    lines = [x for x in text.splitlines() if not x.startswith("#")]
    for bad in (text + f"{through},one more day\n", "\n".join(lines[:1] + lines[2:])):      # a date added, a date removed
        open(path, "w").write(bad)
        for go in todo:
            with pytest.raises(SystemExit, match="not the ones frozen"):
                go()
    os.remove(path)
    for go in todo:
        with pytest.raises(SystemExit, match="calendar .* not found"):
            go()
    assert Rulebook.load("config/rulebook_v1.json").algo_config() is not None            # v1 as tagged


def test_calendar_fingerprints_follow_the_written_rule():
    import hashlib
    nt = json.load(open(os.path.join(ROOT, V2)))["no_trade"]
    fp = nt["calendar_fingerprints"]
    assert set(fp) == {"through", nt["event_calendar"], nt["holiday_calendar"], nt["extra_calendar"]}
    for path in set(fp) - {"through"}:
        days = sorted({x.split(",")[0] for x in open(os.path.join(ROOT, path)) if x[:2] == "20"})
        want = hashlib.sha256("\n".join(d for d in days if d <= fp["through"]).encode()).hexdigest()[:16]
        assert fp[path] == want == calendar_fingerprint(load_event_days(os.path.join(ROOT, path)), fp["through"])


# ---- rulebook file, expiries ---------------------------------------------------------------------------------------
def test_the_rulebook_has_no_repeated_key_and_one_arm_per_level():
    def once(pairs):
        assert len({k for k, _ in pairs}) == len(pairs), pairs
        return dict(pairs)
    raw = json.loads(open(os.path.join(ROOT, V2)).read(), object_pairs_hook=once)
    raw["setup_5m"]["arms_per_level"] = 2
    with pytest.raises(SystemExit, match="arms_per_level"):
        Rulebook(raw, V2).smc_config()


def test_the_expiry_after_a_change_of_weekday():
    """28 Aug 2025 is the last Thursday expiry; the next one is Tuesday 2 Sep 2025, not Thursday 4 Sep."""
    d = date(2025, 8, 28)
    assert ContractMaster.from_rules(d, d).trade_expiry(d) == date(2025, 9, 2)
    assert trade_expiry(d, True, True, expiry_weekday_on(d), weekday_on=expiry_weekday_on) == date(2025, 9, 2)
    buy = TradeIntent("x", "long_premium", 1, [LegSpec("CE", 0, +1)], ExitPlan("spot"), None, 25000.0, "x", {})
    ((_, contract, _),) = build_engine(AlgoConfig(), [])._resolve(buy, 25000.0, d)
    assert contract.expiry == date(2025, 9, 2)
    assert ContractMaster.from_rules(date(2025, 8, 21), date(2025, 8, 21)).trade_expiry(date(2025, 8, 21)) == d
    spot = random_walk_minutes(1, seed=1, start_date=d)
    assert set(option_candles(spot, Rulebook.load(os.path.join(ROOT, "config/rulebook_v1.json")).algo_config(), 1).expiry) == {d, date(2025, 9, 2)}
