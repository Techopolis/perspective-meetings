"""Compare the Mac acceptance table with Windows menu registrations without importing Windows code."""
import argparse
import ast
from collections import Counter
from pathlib import Path

TABLE = Path(__file__).resolve().parents[1] / "docs/mac-parity.md"


def commands(root):
    package = root / "perspective_meetings"
    features = ast.parse((package / "features.py").read_text(encoding="utf-8"))
    flags = {n.targets[0].id: ast.literal_eval(n.value) for n in features.body
             if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
             and n.targets[0].id == "SHOW_REMOTE_CALENDARS"}
    tree = ast.parse((package / "app.py").read_text(encoding="utf-8"))
    menu, = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "make_menus"]

    def visit(node, title=None):
        if isinstance(node, ast.If) and ast.unparse(node.test) == "features.SHOW_REMOTE_CALENDARS":
            for child in node.body if flags["SHOW_REMOTE_CALENDARS"] else node.orelse:
                yield from visit(child, title)
            return
        if isinstance(node, ast.For) and isinstance(node.target, ast.Tuple) and ast.unparse(node.target.elts[0]) == "title":
            for row in ast.literal_eval(node.iter):
                for child in node.body:
                    yield from visit(child, row[0])
            return
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "self.register":
            arg = node.args[1]
            yield title if title and ast.unparse(arg) == "title" else ast.literal_eval(arg)
        for child in ast.iter_child_nodes(node):
            yield from visit(child, title)

    return Counter(visit(menu))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windows", type=Path)
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    expected = commands(args.windows)
    covered = Counter()
    results = Counter()
    for line in TABLE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith(("| Windows commands", "| ---")):
            continue
        names, state, outcome, evidence = (part.strip() for part in line.strip("|").split("|"))
        if not names.startswith("Workflow — "):
            covered.update(names.split(" / "))
        if state not in ("Gap", "Check", "Pass") or not outcome or (
                state == "Pass" and "](" not in evidence):
            raise SystemExit(f"Invalid result or missing evidence: {names}")
        results[state] += 1
    if not expected or expected != covered:
        raise SystemExit(f"Unmapped: {list((expected-covered).elements())}, stale: {list((covered-expected).elements())}")
    print(f"{sum(expected.values())} Windows commands mapped. {dict(results)}")
    if args.release and (results["Gap"] or results["Check"]):
        raise SystemExit("Parity incomplete. Review docs/mac-parity.md.")


if __name__ == "__main__":
    main()
