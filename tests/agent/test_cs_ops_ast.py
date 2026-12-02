"""Spec §17 "Allowlist only": no code path from a hub payload to command
text. See lane-A plan Task A12 for the six parts of the proof."""
import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
AGENT = REPO / "agent" / "gc_agent"
CS = AGENT / "chemstation"
OPS = CS / "ops.py"
BUILDERS = {"_cmd_load_method", "_cmd_set_sample", "_cmd_set_vial", "_cmd_run_method",
            "_cmd_abort"}
COMMAND_WORDS = ("LoadMethod ", "RunMethod ", "_SAMPLE$ =")


def _tree(p):
    return ast.parse(p.read_text(encoding="utf-8"), filename=str(p))


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _function_of(node, parents):
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    return None


def _sources():
    return sorted(AGENT.rglob("*.py"))


def test_only_ops_send_calls_execute():
    found = 0
    for p in _sources():
        tree = _tree(p)
        parents = _parents(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "execute":
                pytest.fail("%s:%d names 'execute' as a string" % (p, node.lineno))
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "execute" and len(node.args) + len(node.keywords) >= 3):
                fn = _function_of(node, parents)
                assert p == OPS and fn is not None and fn.name == "_send", \
                    "%s:%d calls .execute(...)" % (p, node.lineno)
                found += 1
    assert found == 1


def test_nobody_else_touches_the_sender_or_the_builders():
    for p in _sources():
        if p == OPS:
            continue
        for node in ast.walk(_tree(p)):
            name = (node.id if isinstance(node, ast.Name) else node.attr
                    if isinstance(node, ast.Attribute) else node.name
                    if isinstance(node, ast.alias) else None)
            if name and (name == "_send" or name.startswith("_cmd_")):
                pytest.fail("%s:%d uses %s" % (p, node.lineno, name))


def test_every_send_carries_a_builder_result():
    tree = _tree(OPS)
    parents = _parents(tree)
    builders = {f.name for f in tree.body if isinstance(f, ast.FunctionDef)
                and f.name.startswith("_cmd_")}
    assert builders == BUILDERS
    sends = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "_send"]
    assert len(sends) >= 5
    for call in sends:
        assert len(call.args) == 6 and not call.keywords, ast.dump(call)
        consent = call.args[5]                 # consent is asked again right before each command
        assert isinstance(consent, ast.Name) and consent.id == "consent", ast.dump(call)
        cmd = call.args[2]
        if isinstance(cmd, ast.Call):
            assert isinstance(cmd.func, ast.Name) and cmd.func.id in builders
            continue
        assert isinstance(cmd, ast.Name), ast.dump(cmd)
        fn = _function_of(call, parents)
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
        assert cmd.id not in params, "%s is a parameter of %s" % (cmd.id, fn.name)
        stores = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == cmd.id
                  and isinstance(n.ctx, ast.Store)]
        assert len(stores) == 1, "%s is bound %d times in %s" % (cmd.id, len(stores), fn.name)
        stmt = parents[stores[0]]
        assert isinstance(stmt, ast.Assign) and stmt.targets == [stores[0]]
        v = stmt.value
        assert isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in builders


def test_each_builder_validates_its_argument_first():
    tree = _tree(OPS)
    for f in tree.body:
        if not (isinstance(f, ast.FunctionDef) and f.name.startswith("_cmd_")):
            continue
        a = f.args
        params = [x.arg for x in a.args]
        assert len(params) <= 1 and not a.kwonlyargs and not a.vararg and not a.kwarg \
            and not a.defaults, f.name
        body = [s for s in f.body if not (isinstance(s, ast.Expr)
                                          and isinstance(s.value, ast.Constant))]
        if params:
            first = body[0]
            assert isinstance(first, ast.If) and not first.orelse, f.name
            assert isinstance(first.test, ast.UnaryOp) and isinstance(first.test.op, ast.Not)
            call = first.test.operand
            assert (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "rules"
                    and call.func.attr.startswith("valid_")), f.name
            assert isinstance(call.args[0], ast.Name) and call.args[0].id == params[0]
            assert isinstance(first.body[0], ast.Raise)
        rets = [n for n in ast.walk(f) if isinstance(n, ast.Return)]
        assert len(rets) == 1, f.name
        consts = set()
        for n in ast.walk(rets[0].value):
            assert not isinstance(n, (ast.Call, ast.JoinedStr, ast.Attribute)), f.name
            if isinstance(n, ast.Name):
                assert n.id in params or n.id.isupper(), (f.name, n.id)
                if n.id not in params:
                    consts.add(n.id)
        for c in consts:
            assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                       and n.func.attr == "fullmatch"
                       and any(isinstance(x, ast.Name) and x.id == c for x in n.args)
                       for n in ast.walk(f)), "%s returns %s unchecked" % (f.name, c)


def test_no_fstrings_and_command_words_only_in_builders():
    tree = _tree(OPS)
    parents = _parents(tree)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.JoinedStr), "ops.py:%d uses an f-string" % node.lineno
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and any(w in node.value for w in COMMAND_WORDS)
                and not isinstance(parents.get(node), ast.Expr)):
            fn = _function_of(node, parents)
            assert fn is not None and fn.name in BUILDERS, "ops.py:%d" % node.lineno


def test_hostile_payloads_never_reach_chemstation(cs, phase0_done):
    from gc_agent.chemstation import ops
    hostile = ['40329"\nRunMacro "evil.mac', 'x"; LoadMethod _MethPath$, "EVIL.M',
               "A" * 500, "‮40329", "40329\r"]
    for h in hostile:
        for kw in ({"name": h}, {"data_file": h}):
            args = dict(name="40329", vial=1, data_file="GC2_R1", consent=True,
                        expected_inst="GC2")
            args.update(kw)
            with pytest.raises(ops.BadArgument):
                ops.run_vial(cs, **args)
        with pytest.raises(ops.BadArgument):
            ops.load_method(cs, h, consent=True)
    assert cs.executed == []


def _builds_a_string(node):
    for n in ast.walk(node):
        if isinstance(n, ast.JoinedStr):
            return True
        if (isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mod, ast.Add))
                and any(isinstance(s, ast.Constant) and isinstance(s.value, str)
                        for s in (n.left, n.right))):
            return True
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("format", "join", "replace")):
            return True
    return False


@pytest.mark.parametrize("name", ["runner.py", "executor.py", "bridge.py"])
def test_no_built_string_is_handed_to_ops(name):
    """Part 6: the runner, executor and bridge pass ops only names,
    attributes, subscripts and constants, never a string they built."""
    tree = _tree(CS / name)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
             and n.func.value.id == "ops"]
    assert calls, name
    for c in calls:
        for a in list(c.args) + [k.value for k in c.keywords]:
            assert not _builds_a_string(a), "%s:%d passes a built string to ops" % (name, c.lineno)
