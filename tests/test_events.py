from yoraito_expenses.events import EventLog


def test_chain_verifies_and_detects_edit(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    for i in range(3):
        log.append("expense.created", f"x{i}", "alice", {"n": i})
    assert log.verify() == (True, None)
    text = (tmp_path / "e.jsonl").read_text().replace('"n": 1', '"n": 9')
    (tmp_path / "e.jsonl").write_text(text)
    # editing line 2's content changes its hash, so line 3 no longer links to it
    assert log.verify() == (False, 3)


def test_detects_deleted_line(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    for i in range(3):
        log.append("expense.created", f"x{i}", "alice")
    lines = (tmp_path / "e.jsonl").read_text().splitlines()
    (tmp_path / "e.jsonl").write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert log.verify() == (False, 2)
