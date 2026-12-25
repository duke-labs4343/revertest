from dataclasses import replace

import pytest

from revertest import brace_source
from revertest.diff import parse_hunks
from revertest.probes import build_plan, group


def hollowed(source, lang):
    data = source.encode()
    return {
        function.name: brace_source.hollow(data, function).decode()
        for function in brace_source.functions(data, lang)
    }


def plan_for(repo, name, before, after):
    base = repo.commit({"README.md": "start\n", name: before})
    head = repo.commit({name: after})
    return build_plan(repo.path, base, head)


def titles(plan):
    return [(probe.kind, probe.label, probe.title) for probe in plan.probes]


@pytest.mark.parametrize(
    ("signature", "stub"),
    [
        ("func f() {", "func f() { return;"),
        ("func f(a, b int) error {", "func f(a, b int) (_ error) { return;"),
        ("func f() (int, error) {", "func f() (_ int, _ error) { return;"),
        ("func f() (n int, err error) {", "func f() (n int, err error) { return;"),
        ("func f() (a, b int) {", "func f() (a, b int) { return;"),
        ("func f() map[K]func(int) bool {", "func f() (_ map[K]func(int) bool) { return;"),
        ("func f() (chan int, func(a T)) {", "func f() (_ chan int, _ func(a T)) { return;"),
        ("func f() interface{} {", "func f() (_ interface{}) { return;"),
        ("func f(g func() (int, error)) *T {", "func f(g func() (int, error)) (_ *T) { return;"),
        ("func f[T any](a T) T {", "func f[T any](a T) (_ T) { return;"),
        ("func (r *Route) f() bool {", "func (r *Route) f() (_ bool) { return;"),
    ],
)  # fmt: skip
def test_hollow_go(signature, stub):
    (result,) = hollowed(f"{signature}\n\twork()\n}}\n", "go").values()
    assert result == f"{stub}\n\twork()\n}}\n"


def test_go_functions_have_the_name_of_their_type():
    source = (
        "func (r *Route) Use(a int) {\n\twork()\n}\n\nfunc (l List[T]) Len() int { return l.n }\n"
    )
    assert list(hollowed(source, "go")) == ["Route.Use", "List.Len"]
    assert "Len() (_ int) { return; return l.n }" in hollowed(source, "go")["List.Len"]


@pytest.mark.parametrize(
    ("start", "name"),
    [
        ("function f(a) {", "f"),
        ("export default async function f(a) {", "f"),
        ("function* f(a = {}, ...rest) {", "f"),
        ("const f = (a) => {", "f"),
        ("export const f = async (a) => {", "f"),
        ("const f = a => {", "f"),
        ("exports.f = function (a) {", "exports.f"),
        ("res.f = function f(a) {", "res.f"),
        ("  f(a) {", "f"),
        ("  static async #f(a) {", "#f"),
        ("  get f() {", "f"),
        ("  f: function (a) {", "f"),
    ],
)
def test_javascript_functions(start, name):
    indent = start[: len(start) - len(start.lstrip())]
    source = f"{start}\n{indent}  work();\n{indent}}}\n"
    assert hollowed(source, "js") == {name: source.replace("{\n", "{ return;\n", 1)}


@pytest.mark.parametrize(
    "source",
    [
        "if (a) {\n  b();\n}\n",
        "} else if (a) {\n  b();\n}\n",
        "for (const a of b) {\n  c();\n}\n",
        "describe('x', () => {\n  a();\n});\n",
        "const a = (b + c);\n",
        "const a = {\n  b: 1,\n};\n",
        "class A extends B {\n}\n",
        "  constructor(a) {\n    super(a);\n  }\n",
        "function f() {\n  // nothing yet\n}\n",
        "const f = (a) => a + 1;\n",
        "const f = (a) => ({\n  a,\n});\n",
        "const f = (a) => ({ a });\n",
        "function f() {}\n",
        "  async (a) => {\n    b();\n  },\n",
        "function f(): {\n  a: string;\n} {\n  return b;\n}\n",
    ],
)
def test_what_is_not_a_javascript_function(source):
    assert hollowed(source, "js") == {}


def test_typescript_signatures():
    source = "export function f<T>(\n  a: T,\n  b: string,\n): Promise<T> {\n  work();\n}\n"
    assert hollowed(source, "ts") == {
        "f": source.replace("> {\n", "> { return undefined as any;\n"),
    }


def test_new_functions_are_emptied_and_the_edit_next_to_them_is_undone(repo):
    before = "const a = 1;\nmodule.exports = { a };\n"
    after = (
        "const a = 2;\n\n// Doubles it.\nfunction double(x) {\n  return x * 2;\n}\n"
        "module.exports = { a };\n"
    )
    plan = plan_for(repo, "m.js", before, after)
    assert titles(plan) == [
        ("hollow", "4-6", "empty the new function double()"),
        ("revert", "1", "put the old code back"),
    ]
    assert plan.probes[1].content.decode() == after.replace("= 2", "= 1")
    assert plan.skipped == []


def test_new_lines_that_are_left_in_place_are_reported(repo):
    after = "const a = 2;\nfunction f(x) {\n  return x;\n}\nstart();\n"
    plan = plan_for(repo, "m.js", "const a = 1;\n", after)
    assert [probe.kind for probe in plan.probes] == ["hollow", "revert"]
    assert "not its other statements" in plan.skipped[0].reason


def test_an_opening_and_its_closing_bracket_are_undone_together(repo):
    before = "function f(a) {\n  a.b();\n  a.c();\n  a.d();\n}\n"
    after = "function f(a) {\n  if (a) {\n  a.b();\n  a.c();\n  }\n  a.d();\n}\n"
    plan = plan_for(repo, "m.js", before, after)
    assert [probe.content.decode() for probe in plan.probes] == [before]


@pytest.mark.parametrize("name", ["m.js", "m.rs", "m.java"])
def test_what_would_leave_a_bracket_open_is_skipped(repo, name):
    plan = plan_for(repo, name, "a();\n", "a();\n}\n")
    assert plan.probes == []
    assert "brackets" in plan.skipped[0].reason


def test_an_edit_that_git_mixes_up_with_new_functions_is_undone_as_a_whole(repo):
    """git can match the end of the old function with the end of the last new one."""
    before = "func A(v int) bool {\n\tif v == 1 {\n\t\treturn true\n\t}\n\treturn false\n}\n"
    after = (
        "func A(v int) bool {\n\treturn b(v) && c(v)\n}\n\n"
        "func b(v int) bool {\n\tprintln(v)\n\treturn v > 1\n}\n\n"
        "func c(v int) bool {\n\tif v == 2 {\n\t\treturn false\n\t}\n\treturn v < 9\n}\n"
    )
    plan = plan_for(repo, "m.go", before, after)
    assert [probe.kind for probe in plan.probes][:1] == ["hollow"]
    assert plan.probes[1].content.count(b"{") == plan.probes[1].content.count(b"}")
    assert plan.skipped == []


def test_a_group_undoes_overlapping_parts_once(repo):
    """The first probe leaves out f(), and the second needs the whole hunk with f() in it."""
    before = "let a = 1;\nkeep();\nlet c = old;\n"
    after = "let a = b;\nfunction f(x) {\n  return x;\n}\nkeep();\nlet c = f(1);\n"
    base = repo.commit({"m.js": before})
    plan = build_plan(repo.path, base, repo.commit({"m.js": after}))
    edit, use = (probe for probe in plan.probes if probe.kind == "revert")
    (whole,) = [h for h in parse_hunks(file_diff_of(repo, base)) if h.new_start == 1]
    both = replace(use, hunks=(*use.hunks, whole))
    assert group(after.encode(), [edit, both]).content.decode() == before


def file_diff_of(repo, base):
    return repo.git("diff", "-U0", base, "--", "m.js").encode() + b"\n"


def test_brackets_in_strings_and_comments_do_not_count():
    assert brace_source.balance((b"f('(', \"[\"); // {\n", b"g({\n")) == (1, 0, 1)


def test_a_javascript_name_is_undone_with_its_uses(repo):
    before = "\n".join(["const a = 1;", "f(a);", "g(a);", "h(a);", ""])
    after = "\n".join(["const a = 1;", "const max = 5;", "f(a);", "g(a, max);", "h(a);", ""])
    plan = plan_for(repo, "m.js", before, after)
    assert [probe.content.decode() for probe in plan.probes] == [
        before,
        after.replace("g(a, max)", "g(a)"),
    ]
    assert plan.probes[0].title == "remove 1 line, together with the changes at 4"


def test_old_code_gets_its_old_definition_back(repo):
    before = 'const { join } = require("path");\nf();\nmodule.exports = join(a, b);\n'
    after = 'f();\nmodule.exports = a + "/" + b;\n'
    plan = plan_for(repo, "m.js", before, after)
    assert plan.probes[-1].content.decode() == before


def test_go_imports_and_variables_are_never_left_unused(repo):
    before = 'package m\n\nimport (\n\t"os"\n)\n\nfunc F() int {\n\tos.Getpid()\n\treturn 1\n}\n'
    after = (
        'package m\n\nimport (\n\t"os"\n\t"strings"\n)\n\nfunc F() int {\n'
        '\tn := strings.Count("a", "a")\n\tos.Getpid()\n\treturn n\n}\n'
    )
    plan = plan_for(repo, "m.go", before, after)
    assert [probe.content.decode() for probe in plan.probes] == [before]


def test_the_same_go_variable_in_two_functions_is_not_mixed_up(repo):
    body = "func {}() int {{\n\tn := {}\n\tg()\n\treturn n\n}}\n"
    before = "package m\n\n" + body.format("A", 1) + "\n" + body.format("B", 1)
    after = before.replace("n := 1", "n, _ := two()").replace("return n", "return n + 1")
    plan = plan_for(repo, "m.go", before, after)
    assert len(plan.probes) == 4
    assert all("together" not in probe.title for probe in plan.probes)


def test_removed_functions_are_skipped(repo):
    before = "f();\n\n// Old.\nfunction old(a) {\n  return a;\n}\n"
    plan = plan_for(repo, "m.js", before, "f();\n")
    assert plan.probes == []
    assert "only removes definitions" in plan.skipped[0].reason


@pytest.mark.parametrize(
    ("before", "after", "same"),
    [
        ("f(\n  a,\n  b,\n);\n", "f(a, b);\n", True),
        ("f('a'); // old\n", 'f("a");\n', True),
        ("import type { A } from 'a';\nf();\n", "f();\n", True),
        ("import type {\n  A,\n} from 'a';\ntype B<T> =\n  | T[];\nf();\n", "f();\n", True),
        ("import { type } from 'a';\nf();\n", "f();\n", False),
        ("f('a b');\n", "f('a  b');\n", False),
        ("f(a, b);\n", "f(b, a);\n", False),
        ("return a;\n", "return\na;\n", False),
        ("f(`a\n b`);\n", "f(`a b`);\n", False),
        ("f('\"');\n", "f('\\'');\n", False),
    ],
)
def test_layout(repo, before, after, same):
    plan = plan_for(repo, "m.ts", before, after)
    assert bool(plan.probes) is not same


def test_spaces_matter_inside_a_long_string(repo):
    plan = plan_for(repo, "m.js", "f(`\n  a: b\n`);\n", "f(`\n    a: b\n`);\n")
    assert len(plan.probes) == 1


def test_line_breaks_matter_next_to_a_preprocessor(repo):
    plan = plan_for(repo, "m.c", "#define A 1\nint b;\n", "#define A 1 int b;\n")
    assert len(plan.probes) == 1


@pytest.mark.parametrize(
    ("before", "after", "probes"),
    [
        ("/**\n  Adds.\n\n  f(1)\n*/\nf();\n", "/**\n  Adds up.\n\n  f(2)\n*/\nf();\n", 0),
        ("/*\n f(1)\n*/\nf();\n", "/*\n f(1)\n g(1)\n*/\nf();\n", 0),
        ("/*\n f(1)\n g(1)\n*/\nf();\n", "/*\n f(1)\n*/\nf();\n", 0),
        ("/* a */\nf(1);\n/* b */\n", "/* a */\nf(2);\n/* b */\n", 1),
        ("a = /x/*2;\nf(1);\ng();\n/* b */\n", "a = /x/*2;\nf(2);\ng();\n/* b */\n", 1),
    ],
)
def test_long_comments_are_skipped(repo, before, after, probes):
    assert len(plan_for(repo, "m.js", before, after).probes) == probes


TYPES = """\
import type { A } from './a';

// What f() takes.
export interface Options {
  size: number;

  next(): Promise<void>;
}

export type Mode =
  | 'fast'
  | 'slow';

f(1);
"""


@pytest.mark.parametrize(
    ("old", "new", "probes"),
    [
        ("  size: number;\n", "  size: number;\n  name?: string;\n", 0),
        ("  | 'slow';\n", "  | 'slow'\n  | 'off';\n", 0),
        ("import type { A } from './a';\n", "import type { A, B } from './a';\n", 0),
        ("f(1);\n", "export type { C } from './c';\nf(1);\n", 0),
        ("f(1);\n", "declare interface D {\n  a: 1;\n}\n\nf(1);\n", 0),
        ("f(1);\n", "f(2);\n", 1),
        ("f(1);\n", "type E = 1;\nf(2);\n", 1),
        ("f(1);\n", "f(1);\ntype = 2;\n", 1),
        ("f(1);\n", "f(1);\nconst n = 3\n  * 4;\n", 1),
        ("f(1);\n", "f(1);\nexport enum F {\n  A,\n}\n", 1),
    ],
)
def test_types_are_skipped(repo, old, new, probes):
    plan = plan_for(repo, "m.ts", TYPES, TYPES.replace(old, new))
    assert len(plan.probes) == probes


def test_types_have_no_meaning_in_javascript(repo):
    assert len(plan_for(repo, "m.js", "type\nx\n", "type x\n  y\n").probes) == 1


def test_a_new_file_with_only_types_is_skipped(repo):
    base = repo.commit({"a.ts": "f();\n"})
    head = repo.commit({"types.ts": TYPES.replace("f(1);\n", "")})
    assert build_plan(repo.path, base, head).probes == []


def test_type_declarations_are_skipped(repo):
    plan = plan_for(repo, "m.d.ts", "declare const a: string;\n", "declare const a: number;\n")
    assert (plan.probes, plan.skipped[0].reason) == ([], "type declarations")
