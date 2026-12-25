import os

import pytest

from revertest import python_source
from revertest.probes import build_plan


def plan_for(repo, before, after, **options):
    base = repo.commit({"README.md": "start\n", **before})
    head = repo.commit(after)
    return build_plan(repo.path, base, head, **options)


def titles(plan):
    return [(probe.kind, probe.label, probe.title) for probe in plan.probes]


def test_edit_becomes_a_revert(repo):
    plan = plan_for(repo, {"m.py": "x = 1\ny = 2\n"}, {"m.py": "x = 1\ny = 3\n"})
    assert titles(plan) == [("revert", "2", "put the old code back")]
    assert plan.probes[0].content == b"x = 1\ny = 2\n"
    assert plan.probes[0].diff == "-y = 2\n+y = 3\n"


def test_new_function_is_emptied_rather_than_removed(repo):
    new = 'def old():\n    return 1\n\n\ndef new(a):\n    """Doc."""\n    b = a\n    return b\n'
    plan = plan_for(repo, {"m.py": "def old():\n    return 1\n"}, {"m.py": new})
    assert titles(plan) == [("hollow", "5-8", "empty the new function new()")]
    assert plan.probes[0].content.decode().endswith('def new(a):\n    """Doc."""\n    return\n')


def test_edit_next_to_a_new_function_is_probed_apart_from_it(repo):
    before = "def a():\n    return 1\n"
    after = "def a():\n    return 2\n\n\ndef b():\n    return 3\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.kind for probe in plan.probes] == ["hollow", "revert"]
    assert plan.probes[1].label == "2"
    assert plan.probes[1].content.decode() == after.replace("return 2", "return 1")


def test_definition_is_undone_together_with_its_uses(repo):
    before = "import os\n\n\ndef a():\n    return 1\n"
    after = "import os\nLIMIT = 5\n\n\ndef a():\n    return LIMIT\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    definition, use = plan.probes
    assert definition.title == "remove 1 line, together with the changes at 6"
    assert definition.content.decode() == before
    assert use.content.decode() == after.replace("return LIMIT", "return 1")


def test_statement_split_over_hunks_is_undone_as_one(repo):
    before = "x = f(\n    1,\n    2,\n)\n"
    after = "x = [\n    1,\n    2,\n]\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.label for probe in plan.probes] == ["1-4"]
    assert plan.probes[0].content.decode() == before


def test_changes_without_behaviour_are_skipped(repo):
    before = 'b = 1\n"""Old."""\n\n\ndef a(x):\n    """Old."""\n    return x  # why\n'
    after = 'b = 1\n"""New."""\n\n\ndef a(x: int) -> int:\n    """New."""\n    return x\n'
    old_files = {"m.py": before, "n.js": "a();\n"}
    plan = plan_for(repo, old_files, {"m.py": after, "n.js": "// b\na();\n"})
    assert plan.probes == []
    assert {skipped.reason for skipped in plan.skipped} == {
        "comments, layout, docstrings or type hints",
        "comments or blank lines",
    }


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("print(1)\n", "print(2)\n"),
        ("def a(x): return 1\n", "def a(x, y): return 1\n"),
        ("if a:\n    b = 1\n", "if a:\n    b = 2\n"),
        ("a: int\n", "a: str\n"),  # dataclasses and pydantic read these at run time
    ],
)
def test_small_changes_in_behaviour_are_not_skipped(before, after):
    assert not python_source.same_behaviour(before.encode(), after.encode())


def test_type_checking_imports_are_skipped():
    before = b"from typing import TYPE_CHECKING\n"
    after = before + b"if TYPE_CHECKING:\n    import os\n"
    assert python_source.same_behaviour(before, after)


def test_files_that_are_not_source_code_are_skipped(repo):
    after = {
        "README.md": "new\n",
        "tests/helper.py": "x = 1\n",
        "app/thing_test.go": "package app\n",
        "gone.py": None,
        "vendored/lib.py": "y = 1\n",
    }
    plan = plan_for(repo, {"gone.py": "z = 1\n"}, after, exclude=["vendored/*"])
    assert plan.probes == []
    assert {skipped.location: skipped.reason for skipped in plan.skipped} == {
        "README.md": "not source code",
        "app/thing_test.go": "test file",
        "gone.py": "deleted file",
        "tests/helper.py": "test file",
        "vendored/lib.py": "excluded",
    }


def test_include_probes_a_file_that_would_be_skipped(repo):
    plan = plan_for(repo, {"q.sql": "a\n"}, {"q.sql": "b\n"}, include=["*.sql"])
    assert [probe.path for probe in plan.probes] == ["q.sql"]


def test_symbolic_link_is_never_followed(repo):
    base = repo.commit({"a.py": "x = 1\n"})
    os.symlink("/etc/hostname", repo.path / "link.py")
    head = repo.commit({})
    plan = build_plan(repo.path, base, head)
    assert [skipped.reason for skipped in plan.skipped] == ["symbolic link or submodule"]


def test_rename_with_an_edit_probes_only_the_edit(repo):
    body = "".join(f"v{i} = {i}\n" for i in range(20))
    plan = plan_for(repo, {"a b.py": body}, {"a b.py": None, "c d.py": body + "w = v1\n"})
    assert titles(plan) == [("revert", "21", "remove 1 line")]


def test_new_file_that_cannot_be_hollowed_is_deleted(repo):
    plan = plan_for(repo, {}, {"new.js": "export const a = 1;\n"})
    assert titles(plan) == [("delete", "1", "remove the new file")]


def test_loose_code_next_to_new_functions_is_reported(repo):
    plan = plan_for(repo, {}, {"new.py": "TABLE = {1: 2}\n\n\ndef f():\n    return TABLE\n"})
    assert [probe.kind for probe in plan.probes] == ["hollow"]
    assert plan.skipped[0].reason == "only its functions are probed, not its other statements"


def test_removed_definitions_are_skipped_but_removed_steps_are_not(repo):
    before = "import os\n\n\ndef a():\n    return 1\n\n\ndef b(x):\n    x += 1\n    return x\n"
    after = "def b(x):\n    return x\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.title for probe in plan.probes] == ["restore 1 line"]
    assert "only removes definitions" in plan.skipped[0].reason


def test_a_renamed_variable_is_undone_everywhere_in_its_function(repo):
    """Alone, `names.add` would find the function of the same name, and fail for that reason."""
    before = "def names():\n    names = set()\n    x = 1\n    names.add(x)\n"
    after = before.replace("names = ", "bound = ").replace("names.add", "bound.add")
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.content.decode() for probe in plan.probes] == [before]


def test_old_code_gets_its_old_import_back(repo):
    before = "import os\n\n\ndef f():\n    return os.sep\n"
    after = "\n\ndef f():\n    return '/'\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.content.decode() for probe in plan.probes] == [before]
    assert (
        plan.probes[0].title
        == "put the old code back, together with the changes at 1 (deleted lines)"
    )


def removing(repo, gone, before="", after="def f():\n    return 1\n"):
    """The number of probes for a change that only takes `gone` out of a file."""
    return len(plan_for(repo, {"m.py": before + gone + after}, {"m.py": before + after}).probes)


def test_removed_variables_that_nothing_reads_are_skipped(repo):
    assert removing(repo, "HAS_X = x is not None\n", before="import x\n") == 0


@pytest.mark.parametrize(
    "gone",
    [
        "LIMIT = connect()\n",  # the call may have mattered
        "app.debug = True\n",
        "__all__ = ['f']\n",
        "LIMIT = 1\nstart()\n",
    ],
)
def test_other_removed_statements_are_still_probed(repo, gone):
    assert removing(repo, gone) == 1


def test_a_variable_replaced_by_a_function_leaves_only_the_function_to_probe(repo):
    before = "import x\n\nHAS_X = x is not None\n"
    after = "import x\n\n\ndef has_x():\n    return x is not None\n"
    plan = plan_for(repo, {"m.py": before}, {"m.py": after})
    assert [probe.kind for probe in plan.probes] == ["hollow"]


def test_a_removed_variable_that_is_still_read_is_probed(repo):
    assert removing(repo, "x = 2\n", before="x = 1\n", after="def f():\n    return x\n") == 1


def test_a_removed_class_attribute_is_probed(repo):
    assert removing(repo, "    timeout = 5\n", before="class A(B):\n    size = 1\n") == 1
    after = "    def f(self):\n        return 1\n"
    assert (
        removing(
            repo,
            "        x = 5\n",
            before="class A(B):\n    def g(self):\n        self.a()\n",
            after=after,
        )
        == 0
    )


def hollowed(source):
    data = source.encode()
    return {f.name: python_source.hollow(data, f).decode() for f in python_source.functions(data)}


def test_hollow_covers_the_shapes_a_function_can_take():
    assert hollowed("def f(): return 1\n") == {"f": "def f(): return\n"}
    assert hollowed("class A:\n    def m(self):\n        return 1\n") == {
        "A.m": "class A:\n    def m(self):\n        return\n"
    }
    assert hollowed("def g():\n    yield 1\n") == {"g": "def g():\n    return; yield\n"}
    assert hollowed("def d():\n    @x\n    def i(): pass\n    return i\n") == {
        "d": "def d():\n    return\n"
    }
    assert hollowed('def u():\n    "é"; return "é"\n') == {"u": 'def u():\n    "é"; return\n'}


def test_functions_that_do_nothing_are_not_hollowed():
    source = 'def a(): pass\ndef b(): ...\ndef c():\n    """Doc."""\ndef d(): return None\n'
    assert hollowed(source) == {}


def test_returning_false_counts_as_doing_something():
    assert "f" in hollowed("def f(): return False\n")


def test_files_without_anything_to_undo_say_why(repo):
    repo.commit({"moved.py": "x = 1\n", "run.py": "x = 1\n", "data.js": b"a\0b\n"})
    (repo.path / "run.py").chmod(0o755)
    repo.git("mv", "moved.py", "new.py")
    repo.write({"data.js": b"a\0c\n", "lib.min.js": "a()\n", "api.pb.go": "package api\n"})
    repo.git("add", "--all")
    repo.git("commit", "--quiet", "--message", "change")
    plan = build_plan(repo.path, "HEAD~1", "HEAD")
    assert plan.probes == []
    assert {skipped.location: skipped.reason for skipped in plan.skipped} == {
        "new.py": "same content, new name or permissions",
        "run.py": "same content, new name or permissions",
        "data.js": "binary file",
        "lib.min.js": "generated file",
        "api.pb.go": "generated file",
    }
