from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from yoraito_expenses import ai_eval
from yoraito_expenses.ocr.types import EngineResult, Line

# receipt -> (ground-truth total, what OCR read, what the model's reply is)
CASES = [
    ("both right", D("10.00"), "10.00", {"total": "10.00"}),
    ("model rescues an OCR miss", D("20.00"), "25.00", {"total": "20.00"}),
    ("model rescues an empty OCR", D("30.00"), None, {"total": "30.00"}),
    ("model would harm a right OCR", D("40.00"), "40.00", {"total": "44.00"}),
    ("model invents an amount", D("50.00"), "50.00", {"total": "999.00"}),
    ("model says null", D("60.00"), "60.00", {"total": None}),
    ("both wrong", D("70.00"), "71.00", {"total": "72.00"}),
    ("model call fails", D("80.00"), "80.00", RuntimeError("connection refused")),
]


def rig(monkeypatch, cases=CASES, extra_unlabelled=1):
    parses = [{"truth": c[1]} for c in cases] + [{"truth": None}] * extra_unlabelled
    monkeypatch.setattr(ai_eval, "get_engines", lambda names=None: ["fake-engine"])
    monkeypatch.setattr(ai_eval, "iter_cord", lambda path, limit=None: iter([(str(i).encode(), p) for i, p in enumerate(parses)]))
    monkeypatch.setattr(ai_eval, "_gt_value", lambda parse, name: parse["truth"])
    state = {"i": -1}

    def run(image, engines, variant, cache):
        state["i"] = int(image)
        lines = [Line(f"TOTAL {cases[state['i']][2]}" if state["i"] < len(cases) and cases[state["i"]][2] else "no total here")]
        return {"fake": EngineResult("fake", lines)}

    monkeypatch.setattr(ai_eval, "run_engines", run)
    monkeypatch.setattr(ai_eval, "analyse", lambda results: ({}, {"total": SimpleNamespace(value=cases[state["i"]][2])}
                                                             if state["i"] < len(cases) and cases[state["i"]][2] else {}))

    class FakeAssistant:
        def read_receipt(self, text, categories, today):
            reply = cases[state["i"]][3]
            if isinstance(reply, Exception):
                raise reply
            fields = {k: v for k, v in reply.items() if v is not None}
            dropped = []
            if "total" in fields and fields["total"] == "999.00":  # what the receipt-text check does to an invented figure
                fields.pop("total")
                dropped.append("total 999.00 does not appear in the receipt text")
            return {"fields": fields, "dropped": dropped, "chars": len(text), "usage": None}

    return FakeAssistant()


def test_every_outcome_is_counted_once_and_unlabelled_receipts_are_left_out(monkeypatch):
    report = ai_eval.evaluate("ignored", rig(monkeypatch))
    assert (report.receipts, report.labelled) == (9, 8)
    assert report.ocr_correct == 5 and report.ocr_empty == 1  # 10, 40, 50, 60, 80 right; 30 empty
    assert report.model_answered == 5 and report.model_correct == 3  # answered: 10, 20, 30, 40(44), 70(72); right: 10, 20, 30
    assert report.model_discarded == 1 and report.model_no_answer == 1 and report.model_failed == 1
    assert report.rescues == 2 and report.harms == 1


def test_the_shipped_policy_is_ocr_first_and_the_model_only_fills_gaps(monkeypatch):
    report = ai_eval.evaluate("ignored", rig(monkeypatch))
    # OCR right on 10, 40, 50, 60, 80 (5); OCR empty on 30 and the model is right (+1); OCR wrong on 20 and 70 stay wrong
    assert report.shipped_correct == 6
    assert report.shipped_correct >= report.ocr_correct  # filling gaps can never lower the OCR-only result


def test_report_numbers_and_rendering(monkeypatch):
    report = ai_eval.evaluate("ignored", rig(monkeypatch))
    d = report.to_dict()
    assert d["ocr_accuracy"] == pytest.approx(5 / 8, abs=1e-4) and d["shipped_policy_accuracy"] == 0.75
    assert d["model_precision_when_answering"] == pytest.approx(3 / 5, abs=1e-4)
    assert d["rescues"] == 2 and d["harms_if_it_could_override"] == 1 and d["model_calls_failed"] == 1
    text = report.render("qwen2.5:3b", True)
    assert "qwen2.5:3b (on this computer)" in text and "8 labelled receipts of 9" in text and "it cannot: OCR keeps the last word" in text
    assert "cloud" in report.render("gpt-x", False)


def test_a_failed_call_is_recorded_not_fatal_and_keeps_ocrs_result(monkeypatch):
    report = ai_eval.evaluate("ignored", rig(monkeypatch))
    assert report.failures == ["RuntimeError: connection refused"]
    only = [c for c in CASES if c[0] == "model call fails"]
    report = ai_eval.evaluate("ignored", rig(monkeypatch, only, extra_unlabelled=0))
    assert report.model_failed == 1 and report.shipped_correct == 1 and report.to_dict()["seconds_per_call"] is None


def test_empty_dataset_is_all_n_a(monkeypatch):
    report = ai_eval.evaluate("ignored", rig(monkeypatch, [], extra_unlabelled=0))
    d = report.to_dict()
    assert d["ocr_accuracy"] is None and d["model_precision_when_answering"] is None and d["shipped_policy_accuracy"] is None


def test_progress_is_reported_per_scored_receipt(monkeypatch):
    seen = []
    ai_eval.evaluate("ignored", rig(monkeypatch), progress=lambda r: seen.append(r.receipts))
    assert seen and seen == sorted(seen)


def test_no_ocr_engine_is_an_error(monkeypatch):
    monkeypatch.setattr(ai_eval, "get_engines", lambda names=None: [])
    with pytest.raises(RuntimeError, match="no OCR engine"):
        ai_eval.evaluate("ignored", object())


def test_cli_refuses_when_ai_is_off(monkeypatch, capsys):
    from yoraito_expenses import cli

    monkeypatch.delenv("YORAITO_EXPENSES_AI", raising=False)
    assert cli.main(["ai-eval", "whatever.parquet"]) == 1
    assert "AI help is off" in capsys.readouterr().out


def test_cli_reports_a_bad_setting_not_a_traceback(monkeypatch, capsys):
    from yoraito_expenses import cli

    monkeypatch.setenv("YORAITO_EXPENSES_AI", "local")
    monkeypatch.setenv("YORAITO_EXPENSES_LLM_MODEL", "m")
    monkeypatch.setenv("YORAITO_EXPENSES_LLM_BASE_URL", "https://api.openai.com")
    assert cli.main(["ai-eval", "whatever.parquet"]) == 1
    assert "requires a model on this computer" in capsys.readouterr().out
